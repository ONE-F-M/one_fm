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
ACTION_MARKER = "TEST-AC-LC-ACTION"
OTHER_DOCTYPE = "Note"
STATES = ("Draft", "Approved")
WEEK_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class TestMoveAttendanceCheckLifecycleToProcessa(FrappeTestCase):
	def setUp(self):
		self.addCleanup(self.cleanup)
		self.cleanup()

	def cleanup(self):
		frappe.delete_doc("Workflow", "Attendance Check", ignore_missing=True, force=True)
		frappe.delete_doc("Assignment Rule", RULE_NAME, ignore_missing=True, force=True)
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

	def create_assignment_rule(self):
		frappe.get_doc(
			{
				"doctype": "Assignment Rule",
				"name": RULE_NAME,
				"document_type": "Attendance Check",
				"assign_condition": "docstatus == 0",
				"rule": "Round Robin",
				"description": "Attendance Check approver",
				"users": [{"user": "Administrator"}],
				"assignment_days": [{"day": day} for day in WEEK_DAYS],
			}
		).insert()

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
