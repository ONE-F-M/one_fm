import frappe
from frappe.model.workflow import get_workflow_name
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.loan_application import get_loan_application_custom_fields
from one_fm.patches.v15_0.move_loan_application_lifecycle_to_processa import execute
from one_fm.setup.custom_field import get_custom_fields

RULE = "Review and Approve Loan Application - Senior Accountant"
WORKFLOW = "Loan Application"
PROCESS_TASK = {"task": "Review and Approve Loan Application"}


def make_rule():
	if frappe.db.exists("Assignment Rule", RULE):
		return
	frappe.get_doc(
		{
			"doctype": "Assignment Rule",
			"name": RULE,
			"document_type": "Loan Application",
			"priority": 0,
			"disabled": 0,
			"description": "A Loan Application requires your review.",
			"assign_condition": "workflow_state == 'Pending Approval'",
			"rule": "Based on Process Task",
			"assignment_days": [{"day": "Monday"}],
			"users": [],
		}
	).insert()


def make_workflow():
	if frappe.db.exists("Workflow", WORKFLOW):
		return
	frappe.get_doc(
		{
			"doctype": "Workflow",
			"workflow_name": WORKFLOW,
			"document_type": "Loan Application",
			"is_active": 1,
			"workflow_state_field": "workflow_state",
			"states": [
				{"state": "Pending", "doc_status": "0", "allow_edit": "System Manager"},
				{"state": "Approved", "doc_status": "1", "allow_edit": "System Manager"},
			],
			"transitions": [
				{
					"state": "Pending",
					"action": "Approve",
					"next_state": "Approved",
					"allowed": "System Manager",
				}
			],
		}
	).insert()


def make_workflow_action():
	action = frappe.get_doc(
		{
			"doctype": "Workflow Action",
			"reference_doctype": "Loan Application",
			"reference_name": "ZZ-NO-SUCH-APPLICATION",
			"status": "Open",
			"permitted_roles": [{"role": "System Manager"}],
		}
	)
	action.flags.ignore_links = True
	action.insert()
	return action.name


def custom_field_count(fieldname):
	return frappe.db.count("Custom Field", {"dt": "Loan Application", "fieldname": fieldname})


class TestLoanApplicationController(FrappeTestCase):
	def test_hooks_have_no_loan_application_override(self):
		overrides = frappe.get_hooks("override_doctype_class")
		self.assertNotIn("Loan Application", overrides)
		self.assertIn("Loan", overrides)

	def test_loan_application_controller_is_the_lending_class(self):
		controller = type(frappe.new_doc("Loan Application"))
		self.assertFalse(hasattr(controller, "create_loan_from_application"))
		self.assertFalse(hasattr(controller, "validate_employee_loan_eligibility"))


class TestLoanApplicationLifecycleMove(FrappeTestCase):
	def test_the_field_definitions(self):
		fields = {row["fieldname"]: row for row in get_loan_application_custom_fields()["Loan Application"]}
		self.assertEqual(list(fields), ["workflow_state", "custom_senior_accountant"])
		self.assertEqual(fields["workflow_state"]["options"], "Workflow State")
		self.assertEqual(fields["workflow_state"]["allow_on_submit"], 1)
		self.assertEqual(fields["custom_senior_accountant"]["options"], "User")
		self.assertEqual(fields["custom_senior_accountant"]["insert_after"], "applicant")
		self.assertEqual(fields["custom_senior_accountant"]["read_only"], 1)

	def test_a_new_site_installs_the_fields(self):
		self.assertIn("Loan Application", get_custom_fields())

	def test_the_patch_removes_the_workflow_and_the_rule(self):
		make_rule()
		make_workflow()
		action = make_workflow_action()
		process_task = frappe.db.exists("Process Task", PROCESS_TASK)
		self.assertEqual(get_workflow_name("Loan Application"), WORKFLOW)

		execute()

		self.assertFalse(frappe.db.exists("Assignment Rule", RULE))
		self.assertFalse(frappe.db.exists("Workflow", WORKFLOW))
		self.assertFalse(get_workflow_name("Loan Application"))
		self.assertFalse(frappe.db.exists("Workflow Action", action))
		self.assertFalse(frappe.db.exists("Workflow Action Permitted Role", {"parent": action}))
		self.assertEqual(custom_field_count("workflow_state"), 1)
		self.assertEqual(custom_field_count("custom_senior_accountant"), 1)
		self.assertEqual(frappe.db.exists("Process Task", PROCESS_TASK), process_task)

	def test_the_patch_can_run_twice(self):
		make_rule()
		make_workflow()
		execute()
		execute()

		self.assertFalse(frappe.db.exists("Workflow", WORKFLOW))
		self.assertEqual(custom_field_count("workflow_state"), 1)
		self.assertEqual(custom_field_count("custom_senior_accountant"), 1)

	def test_the_patch_runs_on_a_site_that_never_had_the_records(self):
		frappe.delete_doc("Assignment Rule", RULE, ignore_missing=True)
		frappe.delete_doc("Workflow", WORKFLOW, ignore_missing=True)
		frappe.db.delete("Custom Field", {"dt": "Loan Application", "fieldname": "workflow_state"})

		execute()

		self.assertEqual(custom_field_count("workflow_state"), 1)
		self.assertEqual(custom_field_count("custom_senior_accountant"), 1)
