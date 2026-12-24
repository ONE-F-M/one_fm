from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.scripts import cleanup_orphan_google_tasks as cleanup

USER = "google-cleanup@example.com"
WARNING = "[Hey!! You cant do that, Close the task in ERPNext] - "


class FakeRequest:
	def __init__(self, fn):
		self.fn = fn

	def execute(self):
		return self.fn()


class FakeTasks:
	"""Stands in for service.tasks(): an in-memory default task list."""

	def __init__(self, tasks, page_size=2, fail_list=False):
		self.tasks = {t["id"]: dict(t) for t in tasks}
		self.page_size = page_size
		self.fail_list = fail_list
		self.calls = []

	def list(self, tasklist, maxResults, showCompleted, showHidden, showDeleted, pageToken=None):
		def run():
			if self.fail_list:
				raise RuntimeError("Google refused")
			ids = sorted(self.tasks)
			start = int(pageToken or 0)
			page = {"items": [self.tasks[i] for i in ids[start : start + self.page_size]]}
			if start + self.page_size < len(ids):
				page["nextPageToken"] = str(start + self.page_size)
			return page

		return FakeRequest(run)

	def delete(self, tasklist, task):
		def run():
			self.calls.append(("delete", task))
			self.tasks.pop(task)
			return ""

		return FakeRequest(run)

	def patch(self, tasklist, task, body):
		def run():
			self.calls.append(("patch", task, body))
			self.tasks[task].update(body)
			return self.tasks[task]

		return FakeRequest(run)


class FakeService:
	def __init__(self, tasks_api):
		self.tasks_api = tasks_api

	def tasks(self):
		return self.tasks_api


def make_todo(status, task_id, title="ERP title"):
	todo = frappe.get_doc(
		{
			"doctype": "ToDo",
			"name": "_t-gclean-" + frappe.generate_hash(length=8),
			"status": status,
			"allocated_to": USER,
			"description": "Cleanup test",
			"custom_google_task_id": task_id,
			"custom_google_task_title": title,
		}
	)
	todo.db_insert()  # no hooks: no Processa map or Google call
	return todo


def task(task_id, status="needsAction", title="Google title"):
	return {"id": task_id, "status": status, "title": title}


class TestCleanupOrphanGoogleTasks(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.commit = patch("frappe.db.commit")
		self.commit.start()

	def tearDown(self):
		self.commit.stop()
		frappe.db.rollback()

	def run_cleanup(self, tasks_api, apply=True, delete_orphans=False):
		with patch("one_fm.overrides.todo.get_google_task_service", return_value=FakeService(tasks_api)):
			return cleanup.execute(apply=apply, users=[USER], delete_orphans=delete_orphans)

	def link_of(self, todo):
		return frappe.db.get_value("ToDo", todo.name, "custom_google_task_id")

	def test_each_task_gets_the_action_for_its_todo(self):
		cancelled = make_todo("Cancelled", "t-cancelled")
		closed = make_todo("Closed", "t-closed")
		closed_done = make_todo("Closed", "t-closed-done")
		open_todo = make_todo("Open", "t-open")
		api = FakeTasks(
			[
				task("t-cancelled"),
				task("t-closed"),
				task("t-closed-done", status="completed"),
				task("t-open"),
				task("t-orphan"),
			]
		)

		summary = self.run_cleanup(api)

		self.assertNotIn("t-cancelled", api.tasks)
		self.assertIsNone(self.link_of(cancelled))
		self.assertEqual(api.tasks["t-closed"]["status"], "completed")
		self.assertEqual(self.link_of(closed), "t-closed")
		self.assertEqual(api.tasks["t-open"]["status"], "needsAction")
		self.assertIn("t-orphan", api.tasks)
		self.assertEqual(
			summary["users"][USER],
			{"delete": 1, "complete": 1, "keep": 2, "orphan": 1},
		)
		self.assertEqual(self.link_of(closed_done), "t-closed-done")
		self.assertEqual(self.link_of(open_todo), "t-open")

	def test_warning_title_is_restored(self):
		make_todo("Closed", "t-warn-closed", title="Approve leave LA-1")
		make_todo("Open", "t-warn-open", title=WARNING + WARNING + "Check timesheet")
		api = FakeTasks(
			[
				task("t-warn-closed", title=WARNING + "Approve leave LA-1"),
				task("t-warn-open", title=WARNING + WARNING + "Check timesheet"),
			]
		)

		self.run_cleanup(api)

		self.assertEqual(api.tasks["t-warn-closed"], {"id": "t-warn-closed", "status": "completed", "title": "Approve leave LA-1"})
		self.assertEqual(api.tasks["t-warn-open"]["title"], "Check timesheet")
		self.assertEqual(api.tasks["t-warn-open"]["status"], "needsAction")

	def test_orphans_deleted_only_when_asked(self):
		api = FakeTasks([task("t-orphan")])
		self.run_cleanup(api)
		self.assertIn("t-orphan", api.tasks)

		self.run_cleanup(api, delete_orphans=True)
		self.assertNotIn("t-orphan", api.tasks)

	def test_link_cleared_when_task_already_gone(self):
		gone = make_todo("Cancelled", "t-gone")
		api = FakeTasks([])

		summary = self.run_cleanup(api)

		self.assertIsNone(self.link_of(gone))
		self.assertEqual(summary["users"][USER], {"link cleared: task already gone": 1})

	def test_shared_task_id_is_not_deleted_while_an_open_todo_uses_it(self):
		make_todo("Cancelled", "t-shared")
		open_todo = make_todo("Open", "t-shared")
		api = FakeTasks([task("t-shared")])

		self.run_cleanup(api)

		self.assertIn("t-shared", api.tasks)
		self.assertEqual(self.link_of(open_todo), "t-shared")

	def test_unreadable_list_skips_the_user_and_changes_nothing(self):
		cancelled = make_todo("Cancelled", "t-cancelled")
		api = FakeTasks([task("t-cancelled")], fail_list=True)

		summary = self.run_cleanup(api)

		self.assertEqual(self.link_of(cancelled), "t-cancelled")
		self.assertEqual(summary["counts"], {"users skipped: task list unreadable": 1})

	def test_user_without_google_service_is_skipped(self):
		with patch("one_fm.overrides.todo.get_google_task_service", return_value=None):
			summary = cleanup.execute(apply=True, users=[USER])
		self.assertEqual(summary["counts"], {"users skipped: no Google service": 1})

	def test_dry_run_changes_nothing(self):
		cancelled = make_todo("Cancelled", "t-cancelled")
		make_todo("Closed", "t-closed")
		api = FakeTasks([task("t-cancelled"), task("t-closed")])

		summary = self.run_cleanup(api, apply=False)

		self.assertEqual(api.calls, [])
		self.assertEqual(self.link_of(cancelled), "t-cancelled")
		self.assertEqual(summary["users"][USER], {"delete": 1, "complete": 1})

	def test_second_run_changes_nothing(self):
		make_todo("Cancelled", "t-cancelled")
		make_todo("Closed", "t-closed")
		make_todo("Cancelled", "t-gone")
		api = FakeTasks([task("t-cancelled"), task("t-closed")])
		self.run_cleanup(api)
		api.calls.clear()

		summary = self.run_cleanup(api)

		self.assertEqual(api.calls, [])
		self.assertEqual(summary["users"][USER], {"keep": 1})
