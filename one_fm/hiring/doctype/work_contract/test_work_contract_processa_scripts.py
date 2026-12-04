# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Work Contract process runs as script tasks.

The scripts live on the site and move with the process export, so their bodies are mirrored
here. test_site_scripts_match_this_file catches a site copy that has drifted from this one.
"""

from unittest.mock import call, patch

import frappe
from frappe.tests.utils import FrappeTestCase

SCRIPTS = {
	"Check Work Contract Action": """# Gate for the Legal tasks: the live Workflow condition and the on_update throws. Never throws.
doc.reload()
act = task_data.get("action")
msg = ""
if act == "Submit for Review" and not doc.rejection_reason:
	msg = frappe._("Enter the Rejection Reason to return the contract for applicant review.")
elif act == "Authority Signed" and not doc.authorized_signatory_document:
	msg = frappe._("Please Attach Document from Authorized Signatory!")
elif act == "Mark Completed" and not doc.employee_received_document:
	msg = frappe._("Please Attach Document from Employee!")
result["step_valid"] = not msg
result["message"] = msg
""",
	"Sync Work Contract Status": """# After each state: sets Status as the Workflow's update_field did, and copies the state onto the
# Onboard Employee (was after_insert / on_update -> update_onboarding_doc). Safe to retry.
doc.reload()
STATUS = {
	"Open": "Open",
	"Submitted for Applicant Review": "Processing",
	"Applicant not Signed": "Process Finished",
	"Completed": "Process Finished",
	"Cancelled": "Process Finished",
}
status = STATUS.get(doc.workflow_state)
if status and doc.status != status:
	frappe.db.set_value("Work Contract", doc.name, "status", status, update_modified=False)
if doc.onboard_employee and frappe.db.exists("Onboard Employee", doc.onboard_employee):
	frappe.db.set_value("Onboard Employee", doc.onboard_employee, {
		"work_contract": doc.name,
		"work_contract_status": doc.workflow_state,
		"work_contract_docstatus": doc.docstatus,
		"work_contract_progress": doc.progress,
	})
result["work_contract_state"] = doc.workflow_state
""",
}


def contract(**values):
	doc = frappe._dict(name="HR-WC-TEST", onboard_employee="HR-EMP-ONB-TEST", progress=0, docstatus=0, status="")
	doc.update(values)
	doc.reload = lambda: None
	return doc


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	exec(SCRIPTS[script_name], {"frappe": frappe, "doc": doc, "task_data": task_data, "result": result, "bpmn_id": "test"})
	return result


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is not None:
				self.assertEqual(saved.strip(), body.strip(), name)


class TestCheckWorkContractAction(FrappeTestCase):
	def check(self, action, **values):
		return run("Check Work Contract Action", contract(**values), action=action)

	def test_submit_for_review_needs_a_reason(self):
		self.assertFalse(self.check("Submit for Review")["step_valid"])
		self.assertTrue(self.check("Submit for Review", rejection_reason="Wrong salary")["step_valid"])

	def test_authority_signed_needs_the_document(self):
		self.assertFalse(self.check("Authority Signed")["step_valid"])
		self.assertTrue(self.check("Authority Signed", authorized_signatory_document="/files/a.pdf")["step_valid"])

	def test_mark_completed_needs_the_received_copy(self):
		self.assertFalse(self.check("Mark Completed")["step_valid"])
		self.assertTrue(self.check("Mark Completed", employee_received_document="/files/b.pdf")["step_valid"])

	def test_other_actions_pass(self):
		self.assertTrue(self.check("Send to Authorised Signatory")["step_valid"])


class TestSyncWorkContractStatus(FrappeTestCase):
	def sync(self, **values):
		with patch.object(frappe.db, "exists", return_value=True), patch.object(frappe.db, "set_value") as set_value:
			run("Sync Work Contract Status", contract(**values))
			run("Sync Work Contract Status", contract(**values))
		return set_value.call_args_list

	def test_sets_status_and_onboarding_mirror(self):
		calls = self.sync(workflow_state="Submitted for Applicant Review", progress=40)
		self.assertIn(call("Work Contract", "HR-WC-TEST", "status", "Processing", update_modified=False), calls)
		self.assertIn(
			call(
				"Onboard Employee",
				"HR-EMP-ONB-TEST",
				{
					"work_contract": "HR-WC-TEST",
					"work_contract_status": "Submitted for Applicant Review",
					"work_contract_docstatus": 0,
					"work_contract_progress": 40,
				},
			),
			calls,
		)

	def test_status_left_alone_when_already_right(self):
		calls = self.sync(workflow_state="Completed", status="Process Finished")
		self.assertFalse([c for c in calls if c.args[0] == "Work Contract"])

	def test_state_without_status_only_mirrors(self):
		calls = self.sync(workflow_state="Submitted to Legal")
		self.assertEqual({c.args[0] for c in calls}, {"Onboard Employee"})
