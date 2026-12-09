import os

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.move_roster_day_off_checker_assignment_to_processa import execute
from one_fm.setup.assignment_rule import create_assignment_rules, delete_assignment_rules

CHECKER_DOCTYPE = "Roster Day Off Checker"
RULE_NAMES = (
	"Roster Day Off Checker - Site Supervisor",
	"Roster Day Off Checker - Project Manager",
)
OTHER_RULE = "Test Other Doctype Assignment Rule"
OTHER_DOCTYPE = "Roster Client Day Off Checker"
CHECKER_NAME = "TEST-RDOC-ASSIGNMENT-MOVE"
DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")


class TestMoveRosterDayOffCheckerAssignmentToProcessa(FrappeTestCase):
	def setUp(self):
		self.addCleanup(self.cleanup)
		self.cleanup()

	def cleanup(self):
		for name in (*RULE_NAMES, OTHER_RULE):
			frappe.delete_doc("Assignment Rule", name, ignore_missing=True, ignore_permissions=True)
		frappe.db.delete("ToDo", {"reference_type": CHECKER_DOCTYPE, "reference_name": CHECKER_NAME})

	def create_rule(self, name, document_type, field):
		frappe.get_doc(
			{
				"doctype": "Assignment Rule",
				"name": name,
				"document_type": document_type,
				"priority": 1,
				"disabled": 0,
				"description": "Test rule",
				"assign_condition": 'status in ("Pending", "Overdue")',
				"unassign_condition": 'status == "Cancelled"',
				"close_condition": 'status == "Completed"',
				"rule": "Based on Field",
				"field": field,
				"assignment_days": [{"day": day} for day in DAYS],
			}
		).insert(ignore_permissions=True)

	def create_checker_rules(self):
		self.create_rule(RULE_NAMES[0], CHECKER_DOCTYPE, "site_supervisor_user")
		self.create_rule(RULE_NAMES[1], CHECKER_DOCTYPE, "project_manager_user")

	def test_patch_removes_both_assignment_rules(self):
		self.create_checker_rules()
		for name in RULE_NAMES:
			self.assertTrue(frappe.db.exists("Assignment Rule", name))

		execute()

		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))

	def test_patch_does_not_raise_when_rules_are_already_gone(self):
		execute()
		execute()

		self.create_checker_rules()
		execute()
		execute()

		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))

	def test_open_todo_on_checker_stays_open(self):
		self.create_checker_rules()
		todo = frappe.get_doc(
			{
				"doctype": "ToDo",
				"allocated_to": "Administrator",
				"reference_type": CHECKER_DOCTYPE,
				"reference_name": CHECKER_NAME,
				"description": "Test checker assignment",
				"status": "Open",
			}
		)
		# No real checker is created, so insert() would fail on the reference. Write the row directly.
		todo.name = frappe.generate_hash(length=10)
		todo.set_user_and_timestamp()
		todo.db_insert()

		execute()

		self.assertFalse(frappe.db.exists("Assignment Rule", RULE_NAMES[0]))
		self.assertTrue(frappe.db.exists("ToDo", todo.name))
		self.assertEqual(frappe.db.get_value("ToDo", todo.name, "status"), "Open")

	def test_patch_keeps_other_assignment_rules(self):
		self.create_checker_rules()
		self.create_rule(OTHER_RULE, OTHER_DOCTYPE, "site_supervisor_user")

		execute()

		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))
		self.assertTrue(frappe.db.exists("Assignment Rule", OTHER_RULE))

	def test_rule_files_are_no_longer_shipped(self):
		folder = frappe.get_app_path("one_fm", "custom", "assignment_rule")
		shipped = [
			file_name
			for file_name in os.listdir(folder)
			if file_name.startswith("roster_day_off_checker_")
		]
		self.assertEqual(shipped, [])

	def test_assignment_rule_setup_still_runs(self):
		create_assignment_rules()
		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))

		delete_assignment_rules()
		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))
