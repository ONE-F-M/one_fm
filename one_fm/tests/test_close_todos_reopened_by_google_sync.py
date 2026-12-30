import json
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime

from one_fm.patches.v15_0 import close_todos_reopened_by_google_sync as patch_mod

USER = "Administrator"
WARNING = "[Hey!! You cant do that, Close the task in ERPNext] - "


class TestCloseToDosReopenedByGoogleSync(FrappeTestCase):
	def make_todo(self, reference_type="Residency Payment Request", source="ERP", modified_by="Administrator",
			title="Action required for Residency Payment Request - RPR-TEST", reopened_minutes_ago=2):
		name = "test-reopen-" + frappe.generate_hash(length=8)
		todo = frappe.get_doc({
			"doctype": "ToDo", "name": name, "status": "Open", "allocated_to": USER,
			"description": "test", "reference_type": reference_type,
			"reference_name": "RPR-TEST" if reference_type else None, "custom_source": source,
			"custom_google_task_id": "gtask-" + name, "custom_google_task_title": title,
		})
		todo.set_user_and_timestamp()
		todo.db_insert()
		frappe.db.set_value("ToDo", name, {
			"modified": add_to_date(now_datetime(), minutes=-reopened_minutes_ago),
			"modified_by": modified_by,
		}, update_modified=False)
		return name

	def add_version(self, todo_name, old, new, minutes_ago=5, owner="someone@one-fm.com"):
		version = frappe.get_doc({
			"doctype": "Version", "ref_doctype": "ToDo", "docname": todo_name,
			"data": json.dumps({"changed": [["status", old, new]], "added": [], "removed": [], "row_changed": []}),
		})
		version.set_new_name()
		version.set_user_and_timestamp()
		version.owner = owner
		version.creation = add_to_date(now_datetime(), minutes=-minutes_ago)
		version.db_insert()

	def found(self):
		return {todo.name: todo.restore_status for todo in patch_mod.find_reopened_todos()}

	def status(self, name):
		return frappe.db.get_value("ToDo", name, "status")

	def test_closed_by_user_then_reopened_by_the_sync_is_found(self):
		name = self.make_todo()
		self.add_version(name, "Open", "Closed")
		self.assertEqual(self.found().get(name), "Closed")

	def test_translated_labels_are_understood(self):
		closed = self.make_todo()
		self.add_version(closed, "مفتوح", "مغلق")
		cancelled = self.make_todo()
		self.add_version(cancelled, "Open", "Canceled")
		found = self.found()
		self.assertEqual(found.get(closed), "Closed")
		self.assertEqual(found.get(cancelled), "Cancelled")

	def test_todo_reopened_with_a_save_is_left_alone(self):
		name = self.make_todo()
		self.add_version(name, "Open", "Closed", minutes_ago=10)
		self.add_version(name, "Closed", "Open", minutes_ago=3, owner="Administrator")
		self.assertNotIn(name, self.found())

	def test_google_made_todo_is_left_alone(self):
		name = self.make_todo(reference_type=None, source="Google Task")
		self.add_version(name, "Open", "Closed")
		self.assertNotIn(name, self.found())

	def test_todo_last_changed_by_a_person_is_left_alone(self):
		name = self.make_todo(modified_by="someone@one-fm.com")
		self.add_version(name, "Open", "Closed")
		self.assertNotIn(name, self.found())

	def test_close_after_the_last_change_is_not_a_reopen(self):
		name = self.make_todo(reopened_minutes_ago=10)
		self.add_version(name, "Open", "Closed", minutes_ago=2)
		self.assertNotIn(name, self.found())

	def test_todo_never_closed_is_left_alone(self):
		name = self.make_todo()
		self.assertNotIn(name, self.found())

	def test_execute_restores_status_without_touching_modified(self):
		name = self.make_todo()
		self.add_version(name, "Open", "Closed")
		modified = frappe.db.get_value("ToDo", name, "modified")
		with patch.object(patch_mod, "queue_google_fix", return_value=False) as queue:
			patch_mod.execute()
		self.assertEqual(self.status(name), "Closed")
		self.assertEqual(frappe.db.get_value("ToDo", name, "modified"), modified)
		self.assertIn(name, queue.call_args.args[0])
		self.assertNotIn(name, self.found())

	def test_google_job_is_not_queued_off_production(self):
		with patch("one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos.is_production", return_value=False), \
				patch("frappe.enqueue") as enqueue:
			self.assertFalse(patch_mod.queue_google_fix(["some-todo"]))
		enqueue.assert_not_called()

	def test_google_job_completes_tasks_with_the_todo_title(self):
		name = self.make_todo(title=WARNING + "Action required for Residency Payment Request - RPR-TEST")
		still_open = self.make_todo()
		frappe.db.set_value("ToDo", name, "status", "Closed", update_modified=False)
		service = MagicMock()
		with patch("one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos.get_service", return_value=service), \
				patch("one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos.use_daily_allowance", return_value=True), \
				patch("one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos.time.sleep"), \
				patch("frappe.log_error"):
			patch_mod.complete_google_tasks([name, still_open])
		calls = service.tasks.return_value.patch.call_args_list
		self.assertEqual(len(calls), 1)
		self.assertEqual(calls[0].kwargs["task"], "gtask-" + name)
		self.assertEqual(calls[0].kwargs["body"], {
			"title": "Action required for Residency Payment Request - RPR-TEST", "status": "completed",
		})
