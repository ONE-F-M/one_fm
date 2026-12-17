import inspect
import os

import frappe
from frappe.modules.patch_handler import get_patches_from_app
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.move_attendance_check_lifecycle_to_processa import execute
from one_fm.setup import assignment_rule as assignment_rule_setup
from one_fm.setup import workflow as workflow_setup

PATCH_NAME = "one_fm.patches.v15_0.move_attendance_check_lifecycle_to_processa"
RULE_NAME = "Action Attendance Check - Approver"
EXTRA_RULE_NAME = "Action Attendance Check - Attendance Manager"
CHECK_MARKER = "TEST-AC-LC-CHECK"
ACTION_MARKER = "TEST-AC-LC-ACTION"
OTHER_DOCTYPE = "Note"
STATES = ("Draft", "Approved")
WEEK_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class TestMoveAttendanceCheckLifecycleToProcessa(FrappeTestCase):
	def setUp(self):
		# Helpdesk refuses to delete any Assignment Rule while no HD Ticket rule exists.
		if frappe.db.exists("DocType", "HD Ticket"):
			if not frappe.db.exists("Assignment Rule", {"document_type": "HD Ticket"}):
				self.create_assignment_rule("TEST-AC-LC HD Ticket", "HD Ticket", disabled=1)
		self.addCleanup(self.cleanup)
		self.cleanup()

	def cleanup(self):
		frappe.delete_doc("Workflow", "Attendance Check", ignore_missing=True, force=True)
		for rule in frappe.get_all(
			"Assignment Rule", filters={"document_type": "Attendance Check"}, pluck="name"
		):
			frappe.delete_doc("Assignment Rule", rule, force=True)
		frappe.db.delete("ToDo", {"reference_name": ["like", f"{CHECK_MARKER}%"]})
		frappe.db.delete("Attendance Check", {"name": ["like", f"{CHECK_MARKER}%"]})
		names = frappe.get_all(
			"Workflow Action", filters={"reference_name": ["like", f"{ACTION_MARKER}%"]}, pluck="name"
		)
		if names:
			frappe.db.delete("Workflow Action Permitted Role", {"parent": ["in", names]})
			frappe.db.delete("Workflow Action", {"name": ["in", names]})

	def create_workflow(self):
		for state in STATES:
			if not frappe.db.exists("Workflow State", state):
				frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": state}).insert()
		if not frappe.db.exists("Workflow Action Master", "Approve"):
			frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": "Approve"}).insert()
		frappe.get_doc(
			{
				"doctype": "Workflow",
				"workflow_name": "Attendance Check",
				"document_type": "Attendance Check",
				"is_active": 1,
				"workflow_state_field": "workflow_state",
				"states": [
					{"state": "Draft", "doc_status": "0", "allow_edit": "All"},
					{"state": "Approved", "doc_status": "0", "allow_edit": "All"},
				],
				"transitions": [
					{"state": "Draft", "action": "Approve", "next_state": "Approved", "allowed": "All"},
				],
			}
		).insert()

	def create_assignment_rule(self, name=RULE_NAME, document_type="Attendance Check", disabled=0):
		frappe.get_doc(
			{
				"doctype": "Assignment Rule",
				"name": name,
				"document_type": document_type,
				"assign_condition": "docstatus == 0",
				"rule": "Round Robin",
				"description": "Attendance Check approver",
				"disabled": disabled,
				"users": [{"user": "Administrator"}],
				"assignment_days": [{"day": day} for day in WEEK_DAYS],
			}
		).insert()

	def create_check_with_todo(self, suffix, docstatus):
		check = frappe.get_doc(
			{"doctype": "Attendance Check", "name": f"{CHECK_MARKER}-{suffix}", "docstatus": docstatus}
		)
		check.db_insert()
		todo = frappe.get_doc(
			{
				"doctype": "ToDo",
				"allocated_to": "Administrator",
				"reference_type": "Attendance Check",
				"reference_name": check.name,
				"assignment_rule": RULE_NAME,
				"description": "Approve the Attendance Check",
			}
		).insert()
		return todo.name

	def create_action(self, reference_doctype, suffix):
		action = frappe.get_doc(
			{
				"doctype": "Workflow Action",
				"reference_doctype": reference_doctype,
				"reference_name": f"{ACTION_MARKER}-{suffix}",
				"status": "Open",
				"workflow_state": "Draft",
				"user": "Administrator",
				"permitted_roles": [{"role": "System Manager"}],
			}
		)
		action.insert(ignore_links=True)
		return action.name

	def test_patch_removes_workflow_and_is_rerunnable(self):
		self.create_workflow()
		self.assertTrue(frappe.db.exists("Workflow", "Attendance Check"))

		execute()
		self.assertFalse(frappe.db.exists("Workflow", "Attendance Check"))

		execute()
		self.assertFalse(frappe.db.exists("Workflow", "Attendance Check"))

	def test_patch_removes_assignment_rule(self):
		self.create_assignment_rule()
		self.assertTrue(frappe.db.exists("Assignment Rule", RULE_NAME))

		execute()
		self.assertFalse(frappe.db.exists("Assignment Rule", RULE_NAME))
		self.assertEqual(frappe.db.count("Assignment Rule", {"document_type": "Attendance Check"}), 0)

	def test_patch_removes_every_attendance_check_rule(self):
		self.create_assignment_rule()
		self.create_assignment_rule(EXTRA_RULE_NAME)

		execute()
		self.assertEqual(frappe.db.count("Assignment Rule", {"document_type": "Attendance Check"}), 0)

	def test_patch_closes_rule_todos_of_finished_checks_only(self):
		self.create_assignment_rule()
		submitted_todo = self.create_check_with_todo("SUBMITTED", 1)
		pending_todo = self.create_check_with_todo("PENDING", 0)

		execute()

		self.assertEqual(frappe.db.get_value("ToDo", submitted_todo, "status"), "Closed")
		self.assertEqual(frappe.db.get_value("ToDo", pending_todo, "status"), "Open")
		self.assertIsNone(frappe.db.get_value("ToDo", pending_todo, "assignment_rule"))
		todo = frappe.get_doc("ToDo", pending_todo)
		todo.status = "Closed"
		todo.save()
		self.assertEqual(frappe.db.get_value("ToDo", pending_todo, "status"), "Closed")

	def test_patch_removes_attendance_check_workflow_actions_only(self):
		check_action = self.create_action("Attendance Check", "AC")
		other_action = self.create_action(OTHER_DOCTYPE, "OTHER")

		execute()

		self.assertFalse(frappe.db.exists("Workflow Action", check_action))
		self.assertFalse(frappe.db.exists("Workflow Action Permitted Role", {"parent": check_action}))
		self.assertTrue(frappe.db.exists("Workflow Action", other_action))
		self.assertTrue(frappe.db.exists("Workflow Action Permitted Role", {"parent": other_action}))

	def test_patch_is_registered(self):
		patches = [line.split()[0] for line in get_patches_from_app("one_fm")]
		self.assertIn(PATCH_NAME, patches)

	def test_setup_no_longer_names_attendance_check_files(self):
		self.assertNotIn('"attendance_check.json"', inspect.getsource(workflow_setup))
		self.assertNotIn('"action_attendance_check_approver.json"', inspect.getsource(assignment_rule_setup))

	def test_workflow_and_assignment_rule_files_are_no_longer_shipped(self):
		workflow_path = frappe.get_app_path("one_fm", "custom", "workflow", "attendance_check.json")
		rule_path = frappe.get_app_path(
			"one_fm", "custom", "assignment_rule", "action_attendance_check_approver.json"
		)
		self.assertFalse(os.path.exists(workflow_path))
		self.assertFalse(os.path.exists(rule_path))
