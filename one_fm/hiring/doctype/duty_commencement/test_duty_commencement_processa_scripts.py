# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Duty Commencement process runs as script tasks.

The scripts live on the site and move with the process export, so their bodies are mirrored
here. test_site_scripts_match_this_file catches a site copy that has drifted from this one.
"""

from unittest.mock import call, patch

import frappe
from frappe.tests.utils import FrappeTestCase

SCRIPTS = {
	"Check Duty Commencement Action": """# Gate for the Duty Commencement tasks. Never throws.
# The record is created without its mandatory fields (create_duty_commencement uses ignore_mandatory),
# so the first state change would fail the mandatory check: ask for them here instead.
doc.reload()
act = task_data.get("action")
msg = ""
if act == "Submit for Review":
	missing = [label for field, label in (("date_of_joining", "Date of Joining"), ("operations_role", "Operations Role")) if not doc.get(field)]
	if missing:
		msg = frappe._("Set {0} before Submit for Review.").format(", ".join(missing))
elif act == "Applicant Signed and Upload" and not doc.attach_duty_commencement:
	# was on_update -> validate_submit
	msg = frappe._("Attach Signed Duty Commencement!")
result["step_valid"] = not msg
result["message"] = msg
""",
	"Sync Duty Commencement Status": """# After each state: copies the state onto the Onboard Employee (was after_insert / on_update -> update_onboarding_doc).
# Safe to retry.
doc.reload()
if doc.onboard_employee and frappe.db.exists("Onboard Employee", doc.onboard_employee):
	frappe.db.set_value("Onboard Employee", doc.onboard_employee, {
		"duty_commencement": doc.name,
		"duty_commencement_status": doc.workflow_state,
		"duty_commencement_docstatus": doc.docstatus,
		"duty_commencement_progress": doc.progress,
	})
result["duty_commencement_state"] = doc.workflow_state
""",
}


def duty(**values):
	doc = frappe._dict(name="DC-TEST", onboard_employee="HR-EMP-ONB-TEST", progress=0, docstatus=0)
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


class TestCheckDutyCommencementAction(FrappeTestCase):
	def check(self, action, **values):
		return run("Check Duty Commencement Action", duty(**values), action=action)

	def test_submit_for_review_needs_joining_date_and_role(self):
		result = self.check("Submit for Review", date_of_joining="2026-12-10")
		self.assertFalse(result["step_valid"])
		self.assertIn("Operations Role", result["message"])
		self.assertTrue(self.check("Submit for Review", date_of_joining="2026-12-10", operations_role="Guard")["step_valid"])

	def test_signed_needs_the_attachment(self):
		self.assertFalse(self.check("Applicant Signed and Upload")["step_valid"])
		self.assertTrue(self.check("Applicant Signed and Upload", attach_duty_commencement="/files/dc.pdf")["step_valid"])

	def test_cancel_passes(self):
		self.assertTrue(self.check("Cancel")["step_valid"])


class TestSyncDutyCommencementStatus(FrappeTestCase):
	def test_copies_the_state_onto_the_onboarding_and_reruns(self):
		with patch.object(frappe.db, "exists", return_value=True), patch.object(frappe.db, "set_value") as set_value:
			doc = duty(workflow_state="Applicant Signed and Uploaded", progress=100)
			run("Sync Duty Commencement Status", doc)
			run("Sync Duty Commencement Status", doc)
		expected = call(
			"Onboard Employee",
			"HR-EMP-ONB-TEST",
			{
				"duty_commencement": "DC-TEST",
				"duty_commencement_status": "Applicant Signed and Uploaded",
				"duty_commencement_docstatus": 0,
				"duty_commencement_progress": 100,
			},
		)
		self.assertEqual(set_value.call_args_list, [expected, expected])

	def test_no_onboarding_writes_nothing(self):
		with patch.object(frappe.db, "set_value") as set_value:
			run("Sync Duty Commencement Status", duty(workflow_state="Open", onboard_employee=None))
		set_value.assert_not_called()
