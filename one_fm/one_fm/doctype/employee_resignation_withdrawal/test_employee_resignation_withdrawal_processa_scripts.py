# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script the Employee Resignation Withdrawal controller runs outside its map.

The script lives on the site and moves between sites with the process export, so its body is
mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted from the
reviewed one. Only the Check Submit script is mirrored: the other scripts of the process were not
in the repository when this was written.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm import processa_rules

CHECK_SUBMIT = "Resignation Withdrawal — Check Submit"

SCRIPTS = {
	CHECK_SUBMIT: """# The replacement Project Manpower Request of a resignation that stops its withdrawal. The
# controller calls blocking_pmr() on every save; it returns the request's name, or None.
BLOCKING_STATES = ("Completed", "Closed", "Fulfilled", "Hired")


def blocking_pmr(employee_resignation):
	pmr_name = frappe.db.get_value("Project Manpower Request", {"employee_resignation": employee_resignation}, "name")
	if pmr_name and frappe.db.get_value("Project Manpower Request", pmr_name, "workflow_state") in BLOCKING_STATES:
		return pmr_name
	return None
""",
}


def ensure_server_script(name=CHECK_SUBMIT):
	"""Insert the mirrored Server Script on this site, the way the process import does."""
	if not frappe.db.exists("Server Script", name):
		frappe.get_doc(
			{
				"doctype": "Server Script",
				"name": name,
				"script_type": "API",
				"api_method": frappe.scrub(name),
				"script": SCRIPTS[name],
			}
		).insert()
	return name


def rules():
	namespace = {"frappe": frappe, "doc": frappe._dict(), "task_data": {}, "result": {}, "bpmn_id": ""}
	exec(SCRIPTS[CHECK_SUBMIT], namespace)
	return namespace


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestBlockingPmr(FrappeTestCase):
	def blocking_pmr(self, pmr_name, state=None):
		values = iter([pmr_name, state])
		with patch.object(frappe.db, "get_value", side_effect=lambda *a, **k: next(values)):
			return rules()["blocking_pmr"]("HR-RES-1")

	def test_no_replacement_request_does_not_block(self):
		self.assertIsNone(self.blocking_pmr(None))

	def test_a_request_still_open_does_not_block(self):
		self.assertIsNone(self.blocking_pmr("PMR-1", "Awaiting Recruiter Approval"))

	def test_a_completed_or_fulfilled_request_blocks(self):
		for state in ("Completed", "Closed", "Fulfilled", "Hired"):
			self.assertEqual(self.blocking_pmr("PMR-1", state), "PMR-1", state)


class TestControllerTrigger(FrappeTestCase):
	def validate(self, site_rules_result):
		doc = frappe.new_doc("Employee Resignation Withdrawal")
		doc.employee_resignation = "HR-RES-1"
		with patch.object(processa_rules, "site_rules", return_value=site_rules_result), patch.object(
			type(doc), "validate_requester"
		), patch.object(type(doc), "set_approver"), patch.object(type(doc), "validate_no_active_withdrawal"):
			doc.validate()

	def test_a_blocking_request_stops_the_withdrawal(self):
		with self.assertRaises(frappe.ValidationError) as context:
			self.validate({"blocking_pmr": lambda resignation: "PMR-1"})
		self.assertIn("replacement Project Manpower Request (PMR-1)", str(context.exception))

	def test_no_blocking_request_lets_it_through(self):
		self.validate({"blocking_pmr": lambda resignation: None})

	def test_a_missing_script_stops_the_save(self):
		with self.assertRaises(frappe.ValidationError) as context:
			self.validate(None)
		self.assertIn("Server Script Resignation Withdrawal — Check Submit is missing", str(context.exception))
