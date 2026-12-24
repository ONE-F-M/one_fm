# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import os

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.assignment_rule.assignment_rule import create_assignment_rule
from one_fm.custom.workflow.workflow import create_workflow
from one_fm.operations.doctype.employee_checkin_issue.employee_checkin_issue import EmployeeCheckinIssue
from one_fm.patches.v15_0.move_employee_checkin_issue_lifecycle_to_processa import (
	ASSIGNMENT_RULE,
	DOCTYPE,
	TICKET_TYPE,
	execute,
)

REFERENCE_NAME = "ECI-TEST-0001"


def legacy_workflow():
	return {
		"name": DOCTYPE,
		"workflow_name": DOCTYPE,
		"document_type": DOCTYPE,
		"is_active": 1,
		"override_status": 0,
		"send_email_alert": 0,
		"workflow_state_field": "workflow_state",
		"doctype": "Workflow",
		"states": [
			{"state": "Draft", "doc_status": "0", "allow_edit": "Employee", "doctype": "Workflow Document State"},
			{
				"state": "Pending Approval",
				"doc_status": "0",
				"allow_edit": "Employee",
				"doctype": "Workflow Document State",
			},
		],
		"transitions": [
			{
				"state": "Draft",
				"action": "Submit for Approval",
				"next_state": "Pending Approval",
				"allowed": "Employee",
				"allow_self_approval": 1,
				"doctype": "Workflow Transition",
			}
		],
	}


def legacy_assignment_rule():
	return {
		"name": ASSIGNMENT_RULE,
		"document_type": DOCTYPE,
		"priority": 0,
		"disabled": 0,
		"description": "Employee Checkin Issue needs your action.",
		"assign_condition": "workflow_state == 'Pending Approval'",
		"unassign_condition": "workflow_state in ('Approved', 'Draft')",
		"close_condition": "workflow_state in ('Approved', 'Draft')",
		"rule": "Based on Field",
		"field": "approver_user_id",
		"doctype": "Assignment Rule",
		"assignment_days": [{"day": "Monday", "doctype": "Assignment Rule Day"}],
		"users": [],
	}


def make_todo(description, assignment_rule=None):
	todo = frappe.get_doc(
		{
			"doctype": "ToDo",
			"allocated_to": "Administrator",
			"reference_type": "User",
			"reference_name": "Administrator",
			"assignment_rule": assignment_rule,
			"description": description,
		}
	).insert(ignore_permissions=True)
	# No Employee Checkin Issue exists on the test site, so repoint the saved row at the DocType
	frappe.db.set_value(
		"ToDo",
		todo.name,
		{"reference_type": DOCTYPE, "reference_name": REFERENCE_NAME},
		update_modified=False,
	)
	return todo


class TestMoveEmployeeCheckinIssueLifecyclePatch(FrappeTestCase):
	def setUp(self):
		# helpdesk refuses to delete any Assignment Rule while no HD Ticket rule exists
		if not frappe.db.exists("Assignment Rule", {"document_type": "HD Ticket"}):
			frappe.get_doc(
				{
					"doctype": "Assignment Rule",
					"name": "Test HD Ticket Rule",
					"document_type": "HD Ticket",
					"disabled": 1,
					"description": "Test",
					"assign_condition": "status == 'Open'",
					"rule": "Round Robin",
					"users": [{"user": "Administrator"}],
					"assignment_days": [{"day": "Monday"}],
				}
			).insert()
		frappe.delete_doc("Workflow", DOCTYPE, ignore_missing=True, ignore_permissions=True)
		frappe.delete_doc("Assignment Rule", ASSIGNMENT_RULE, ignore_missing=True, ignore_permissions=True)
		create_workflow(legacy_workflow())
		create_assignment_rule(legacy_assignment_rule())
		self.assertTrue(frappe.db.exists("Workflow", DOCTYPE), "legacy Workflow was not created")
		self.assertTrue(frappe.db.exists("Assignment Rule", ASSIGNMENT_RULE), "legacy rule was not created")

		self.todo = make_todo("Approve the Employee Checkin Issue", ASSIGNMENT_RULE)
		frappe.db.delete("HD Ticket Type", {"name": TICKET_TYPE})

	def test_patch_removes_workflow_rule_and_todo_and_adds_ticket_type(self):
		execute()

		self.assertFalse(frappe.db.exists("Workflow", DOCTYPE))
		self.assertFalse(frappe.db.exists("Assignment Rule", ASSIGNMENT_RULE))
		self.assertFalse(frappe.db.exists("ToDo", self.todo.name))
		self.assertTrue(frappe.db.exists("HD Ticket Type", TICKET_TYPE))

	def test_patch_keeps_todos_not_made_by_the_assignment_rule(self):
		other = make_todo("Task made by the Processa map")

		execute()

		self.assertTrue(frappe.db.exists("ToDo", other.name))

	def test_patch_can_run_again(self):
		execute()
		execute()

		self.assertFalse(frappe.db.exists("Workflow", DOCTYPE))
		self.assertTrue(frappe.db.exists("HD Ticket Type", TICKET_TYPE))


class TestEmployeeCheckinIssueLegacyCodeRemoved(FrappeTestCase):
	def test_controller_leaves_checks_and_ticket_to_the_map(self):
		for method in ("validate", "on_update", "create_hd_ticket"):
			self.assertFalse(hasattr(EmployeeCheckinIssue, method), method)

	def test_legacy_workflow_and_rule_files_are_gone(self):
		app = frappe.get_app_path("one_fm")
		self.assertFalse(
			os.path.exists(os.path.join(app, "custom", "workflow", "employee_checkin_issue.json"))
		)
		self.assertFalse(
			os.path.exists(
				os.path.join(app, "custom", "assignment_rule", "employee_checkin_issue_approval.json")
			)
		)

	def test_form_has_no_create_ticket_button(self):
		path = frappe.get_app_path(
			"one_fm", "operations", "doctype", "employee_checkin_issue", "employee_checkin_issue.js"
		)
		with open(path) as f:
			self.assertNotIn("create_hd_ticket", f.read())
