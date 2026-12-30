import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime

from one_fm.patches.v15_0.reclassify_finished_todo_statuses import reclassify

ASSIGNEE = "reclassify-assignee@example.com"
OTHER = "reclassify-other@example.com"
RULE = "_Test Reclassify Rule"


def make_todo(status, allocated_to=ASSIGNEE, assignment_rule=RULE, reference_name=None):
	todo = frappe.get_doc(
		{
			"doctype": "ToDo",
			"name": "_t-reclass-" + frappe.generate_hash(length=8),
			"status": status,
			"allocated_to": allocated_to,
			"assignment_rule": assignment_rule,
			"reference_type": "Note" if reference_name else None,
			"reference_name": reference_name,
			"description": "Reclassify test",
		}
	)
	# db_insert: no hooks, so no Processa map or Google call in the test.
	todo.db_insert()
	return todo


def add_version(ref_doctype, docname, owner, changed, seconds_ago=0):
	version = frappe.get_doc(
		{
			"doctype": "Version",
			"ref_doctype": ref_doctype,
			"docname": docname,
			"data": json.dumps({"changed": changed, "added": [], "removed": [], "row_changed": []}),
		}
	)
	version.name = frappe.generate_hash(length=12)
	version.owner = owner
	version.creation = version.modified = add_to_date(now_datetime(), seconds=-seconds_ago)
	version.db_insert()
	return version


def record_status(todo, owner, new_status, old_status="Open", seconds_ago=60):
	return add_version("ToDo", todo.name, owner, [["status", old_status, new_status]], seconds_ago)


class TestReclassifyRuleCancelledToDos(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.commit = patch("frappe.db.commit")
		self.commit.start()

	def tearDown(self):
		self.commit.stop()
		frappe.db.rollback()

	def run_script(self, *todos, apply=True):
		return reclassify(apply=apply, todos=[t.name for t in todos])

	def status_of(self, todo):
		return frappe.db.get_value("ToDo", todo.name, "status")

	def timeline(self, todo):
		rows = frappe.get_all(
			"Version", filters={"ref_doctype": "ToDo", "docname": todo.name}, pluck="data", order_by="creation desc"
		)
		return [json.loads(row)["changed"][0][1:] for row in rows]

	def test_rule_todo_actioned_by_assignee_becomes_closed(self):
		todo = make_todo("Cancelled")
		record_status(todo, ASSIGNEE, "Cancelled")

		self.run_script(todo)

		self.assertEqual(self.status_of(todo), "Closed")
		self.assertEqual(self.timeline(todo)[0], ["Cancelled", "Closed"])

	def test_rule_todo_withdrawn_by_someone_else_stays_cancelled(self):
		todo = make_todo("Cancelled")
		record_status(todo, OTHER, "Cancelled")

		summary = self.run_script(todo)

		self.assertEqual(self.status_of(todo), "Cancelled")
		self.assertEqual(summary["counts"], {"already correct": 1})

	def test_sync_flip_of_a_withdrawn_todo_goes_back_to_cancelled(self):
		# Withdrawn from the assignee, then the old sync wrote Closed without history.
		todo = make_todo("Closed")
		record_status(todo, OTHER, "Cancelled")

		self.run_script(todo)

		self.assertEqual(self.status_of(todo), "Cancelled")
		self.assertEqual(self.timeline(todo)[0], ["Closed", "Cancelled"])

	def test_sync_flip_of_an_actioned_todo_stays_closed_and_timeline_is_fixed(self):
		# Abdullah's case: he actioned it, the rule wrote Cancelled, the sync wrote Closed.
		todo = make_todo("Closed")
		record_status(todo, ASSIGNEE, "Cancelled")

		self.run_script(todo)

		self.assertEqual(self.status_of(todo), "Closed")
		self.assertEqual(self.timeline(todo)[0], ["Cancelled", "Closed"])

	def test_no_rule_todo_closed_only_when_assignee_saved_the_document(self):
		actioned = make_todo("Cancelled", assignment_rule=None, reference_name="note-actioned")
		record_status(actioned, ASSIGNEE, "Cancelled", seconds_ago=60)
		add_version("Note", "note-actioned", ASSIGNEE, [["title", "a", "b"]], seconds_ago=58)

		by_hand = make_todo("Cancelled", assignment_rule=None, reference_name="note-by-hand")
		record_status(by_hand, ASSIGNEE, "Cancelled", seconds_ago=60)
		# A save of the document long before the cancel is not the action.
		add_version("Note", "note-by-hand", ASSIGNEE, [["title", "a", "b"]], seconds_ago=3600)

		self.run_script(actioned, by_hand)

		self.assertEqual(self.status_of(actioned), "Closed")
		self.assertEqual(self.status_of(by_hand), "Cancelled")

	def test_translated_status_in_history_is_understood(self):
		todo = make_todo("Closed")
		record_status(todo, OTHER, "ألغيت", old_status="مفتوح")

		self.run_script(todo)

		self.assertEqual(self.status_of(todo), "Cancelled")

	def test_history_ending_open_or_missing_is_left_alone(self):
		reopened = make_todo("Cancelled")
		record_status(reopened, OTHER, "Open", old_status="Closed")
		no_history = make_todo("Closed")

		summary = self.run_script(reopened, no_history)

		self.assertEqual(self.status_of(reopened), "Cancelled")
		self.assertEqual(self.status_of(no_history), "Closed")
		self.assertEqual(
			summary["counts"],
			{"history not Closed or Cancelled, left alone": 1, "no recorded status change": 1},
		)

	def test_administrator_as_assignee_is_not_treated_as_an_action(self):
		todo = make_todo("Cancelled", allocated_to="Administrator")
		record_status(todo, "Administrator", "Cancelled")

		self.run_script(todo)

		self.assertEqual(self.status_of(todo), "Cancelled")

	def test_dry_run_changes_nothing(self):
		todo = make_todo("Cancelled")
		record_status(todo, ASSIGNEE, "Cancelled")

		summary = self.run_script(todo, apply=False)

		self.assertEqual(summary["counts"], {"Cancelled -> Closed": 1})
		self.assertEqual(self.status_of(todo), "Cancelled")
		self.assertEqual(len(self.timeline(todo)), 1)

	def test_second_run_changes_nothing(self):
		actioned = make_todo("Cancelled")
		record_status(actioned, ASSIGNEE, "Cancelled")
		flipped = make_todo("Closed")
		record_status(flipped, OTHER, "Cancelled")
		self.run_script(actioned, flipped)

		summary = self.run_script(actioned, flipped)

		self.assertEqual(summary["counts"], {"already correct": 2})
		self.assertEqual(len(self.timeline(actioned)), 2)
		self.assertEqual(len(self.timeline(flipped)), 2)
