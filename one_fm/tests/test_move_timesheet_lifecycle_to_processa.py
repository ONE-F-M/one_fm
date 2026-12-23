import inspect
import os

import frappe
from frappe.modules.patch_handler import get_patches_from_app
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.move_timesheet_lifecycle_to_processa import execute
from one_fm.setup import assignment_rule as assignment_rule_setup
from one_fm.setup import workflow as workflow_setup

PATCH_NAME = "one_fm.patches.v15_0.move_timesheet_lifecycle_to_processa"
RULE_NAMES = ("Submit Timesheet -Employee", "Approve Timesheet -Approver")
TODO_MARKER = "TEST-TS-LC-TODO"
ACTION_MARKER = "TEST-TS-LC-ACTION"
OTHER_DOCTYPE = "Note"
STATES = ("Draft", "Approved")
WEEK_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class TestMoveTimesheetLifecycleToProcessa(FrappeTestCase):
	def setUp(self):
		# Helpdesk refuses to delete any Assignment Rule while no HD Ticket rule exists.
		if frappe.db.exists("DocType", "HD Ticket"):
			if not frappe.db.exists("Assignment Rule", {"document_type": "HD Ticket"}):
				self.create_assignment_rule("TEST-TS-LC HD Ticket", "HD Ticket", disabled=1)
		self.addCleanup(self.cleanup)
		self.cleanup()

	def cleanup(self):
		frappe.delete_doc("Workflow", "Timesheet", ignore_missing=True, force=True)
		for rule in frappe.get_all("Assignment Rule", filters={"document_type": "Timesheet"}, pluck="name"):
			frappe.delete_doc("Assignment Rule", rule, force=True)
		frappe.db.delete("ToDo", {"reference_name": ["like", f"{TODO_MARKER}%"]})
		frappe.db.delete("Note", {"name": ["like", f"{TODO_MARKER}%"]})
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
				"workflow_name": "Timesheet",
				"document_type": "Timesheet",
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

	def create_assignment_rule(self, name=RULE_NAMES[0], document_type="Timesheet", disabled=0):
		frappe.get_doc(
			{
				"doctype": "Assignment Rule",
				"name": name,
				"document_type": document_type,
				"assign_condition": "docstatus == 0",
				"rule": "Round Robin",
				"description": "Timesheet approver",
				"disabled": disabled,
				"users": [{"user": "Administrator"}],
				"assignment_days": [{"day": day} for day in WEEK_DAYS],
			}
		).insert()

	def create_rule_todo(self, suffix, rule):
		# The ToDo points at a Note because assigning loads the referenced document.
		note = frappe.get_doc({"doctype": "Note", "title": f"{TODO_MARKER}-{suffix}", "public": 1}).insert()
		todo = frappe.get_doc(
			{
				"doctype": "ToDo",
				"allocated_to": "Administrator",
				"reference_type": "Note",
				"reference_name": note.name,
				"assignment_rule": rule,
				"description": "Approve the Timesheet",
			}
		)
		todo.insert()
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
		self.assertTrue(frappe.db.exists("Workflow", "Timesheet"))

		execute()
		self.assertFalse(frappe.db.exists("Workflow", "Timesheet"))

		execute()
		self.assertFalse(frappe.db.exists("Workflow", "Timesheet"))

	def test_patch_removes_both_timesheet_assignment_rules(self):
		for rule in RULE_NAMES:
			self.create_assignment_rule(rule)

		execute()

		for rule in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", rule))
		self.assertEqual(frappe.db.count("Assignment Rule", {"document_type": "Timesheet"}), 0)

	def test_patch_unlinks_rule_todos_so_they_can_still_be_closed(self):
		for rule in RULE_NAMES:
			self.create_assignment_rule(rule)
		todos = [self.create_rule_todo(f"T{index}", rule) for index, rule in enumerate(RULE_NAMES)]

		execute()

		for name in todos:
			self.assertEqual(frappe.db.get_value("ToDo", name, "status"), "Open")
			self.assertIsNone(frappe.db.get_value("ToDo", name, "assignment_rule"))
			todo = frappe.get_doc("ToDo", name)
			todo.status = "Closed"
			todo.save(ignore_permissions=True)
			self.assertEqual(frappe.db.get_value("ToDo", name, "status"), "Closed")

	def test_patch_removes_timesheet_workflow_actions_only(self):
		timesheet_action = self.create_action("Timesheet", "TS")
		other_action = self.create_action(OTHER_DOCTYPE, "OTHER")

		execute()

		self.assertFalse(frappe.db.exists("Workflow Action", timesheet_action))
		self.assertFalse(frappe.db.exists("Workflow Action Permitted Role", {"parent": timesheet_action}))
		self.assertTrue(frappe.db.exists("Workflow Action", other_action))
		self.assertTrue(frappe.db.exists("Workflow Action Permitted Role", {"parent": other_action}))

	def test_patch_is_registered(self):
		patches = [line.split()[0] for line in get_patches_from_app("one_fm")]
		self.assertIn(PATCH_NAME, patches)

	def test_setup_no_longer_names_timesheet_files(self):
		self.assertNotIn('"timesheet.json"', inspect.getsource(workflow_setup))
		source = inspect.getsource(assignment_rule_setup)
		self.assertNotIn('"submit_timesheet_employee.json"', source)
		self.assertNotIn('"approve_timesheet_approver.json"', source)

	def test_workflow_and_assignment_rule_files_are_no_longer_shipped(self):
		paths = (
			frappe.get_app_path("one_fm", "custom", "workflow", "timesheet.json"),
			frappe.get_app_path("one_fm", "custom", "assignment_rule", "submit_timesheet_employee.json"),
			frappe.get_app_path("one_fm", "custom", "assignment_rule", "approve_timesheet_approver.json"),
		)
		for path in paths:
			self.assertFalse(os.path.exists(path))
