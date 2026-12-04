# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script the Employee Resignation Withdrawal controller runs outside its map.

The script lives on the site and moves between sites with the process export, so its body is
mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted from the
reviewed one. Only Check Submit is mirrored: the controller runs it; the other map scripts are covered
by the end-to-end run of the map.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm import processa_rules

CHECK_SUBMIT = "Resignation Withdrawal — Check Submit"

SCRIPTS = {
	CHECK_SUBMIT: '''# Gate after "Submit for Review". Read-only: never throws, sets result["valid"] and the first approver route.
# Same rules the controller validate() enforces once the state leaves Draft, so the next state change cannot fail.
# The replacement PMR rule is defined once here: the controller's validate runs blocking_pmr() on every save
# through one_fm.one_fm.processa_rules, so the owner edits PMR_DONE in this script only.

# A withdrawal is refused once the replacement PMR reaches one of these states (a replacement is likely hired).
PMR_DONE = ["Completed", "Closed", "Fulfilled", "Hired"]


def blocking_pmr(employee_resignation):
	"""The replacement PMR name when it is already done, else None."""
	if not employee_resignation:
		return None
	pmr = frappe.db.get_value("Project Manpower Request", {"employee_resignation": employee_resignation}, ["name", "workflow_state"], as_dict=True)
	return pmr.name if pmr and pmr.workflow_state in PMR_DONE else None


if bpmn_id:
	errors = []

	if not doc.employee_resignation:
		errors.append("Select the Employee Resignation to withdraw.")
	elif frappe.db.get_value("Employee Resignation", doc.employee_resignation, "workflow_state") == "Withdrawn":
		errors.append("Resignation {0} is already withdrawn.".format(doc.employee_resignation))

	if not (doc.reason or "").strip() or not doc.resignation_withdrawal_letter:
		errors.append("You must provide both a Reason and a Withdrawal Letter to submit a withdrawal.")

	other = frappe.db.get_value(
		"Employee Resignation Withdrawal",
		{"employee": doc.employee, "workflow_state": ["not in", ["Approved", "Rejected"]], "name": ["!=", doc.name]},
		"name",
	)
	if other:
		errors.append("Withdrawal request {0} for this employee is still in progress. Please wait until it is Approved or Rejected before submitting another.".format(other))

	pmr_name = blocking_pmr(doc.employee_resignation)
	if pmr_name:
		errors.append("Cannot withdraw resignation because the replacement Project Manpower Request ({0}) has already been completed or fulfilled. A replacement has likely already been hired. Please contact HR.".format(pmr_name))

	# Workflow conditions on Draft -> Submit for Review
	if doc.is_corporate:
		route = "Line Manager"
	elif doc.shift_category == "Operations":
		route = "Supervisor"
	elif doc.shift_category == "T4":
		route = "T4 Admin"
	else:
		route = ""
		errors.append("Resignation {0} has no Shift Category (Operations or T4). Ask HR to set it, then submit again.".format(doc.employee_resignation))

	# The Line Manager and Supervisor reviews are assigned to the supervisor field.
	if route in ("Line Manager", "Supervisor") and not doc.supervisor:
		errors.append("Employee {0} has no supervisor (Reports To). Ask HR to set it, then submit again.".format(doc.employee))

	result["route"] = route
	result["valid"] = not errors
	if errors:
		message = "This withdrawal needs fixing before it can move on:<br>" + "<br>".join("- " + frappe.utils.escape_html(e) for e in errors)
		doc.add_comment("Comment", message)
		frappe.msgprint(message, title="Cannot submit yet", indicator="orange")
''',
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


def rules(doc=None, bpmn_id=""):
	namespace = {"frappe": frappe, "doc": doc or frappe._dict(), "task_data": {}, "result": {}, "bpmn_id": bpmn_id}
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
	def blocking_pmr(self, pmr=None):
		with patch.object(frappe.db, "get_value", return_value=pmr):
			return rules()["blocking_pmr"]("HR-RES-1")

	def test_no_replacement_request_does_not_block(self):
		self.assertIsNone(self.blocking_pmr(None))

	def test_a_request_still_open_does_not_block(self):
		self.assertIsNone(self.blocking_pmr(frappe._dict(name="PMR-1", workflow_state="Awaiting Recruiter Approval")))

	def test_a_completed_or_fulfilled_request_blocks(self):
		for state in ("Completed", "Closed", "Fulfilled", "Hired"):
			self.assertEqual(self.blocking_pmr(frappe._dict(name="PMR-1", workflow_state=state)), "PMR-1", state)


class TestCheckSubmitGate(FrappeTestCase):
	def gate(self, **fields):
		doc = frappe._dict(
			name="HR-ERW-1", employee="EMP-1", employee_resignation="HR-RES-1", reason="Changed my mind",
			resignation_withdrawal_letter="/files/letter.pdf", is_corporate=0, shift_category="Operations",
			supervisor="sup@example.com",
		)
		doc.update(fields)
		doc.add_comment = lambda *args: None
		with patch.object(frappe.db, "get_value", return_value=None), patch.object(frappe, "msgprint"):
			return rules(doc, bpmn_id="check_submit")["result"]

	def test_each_route(self):
		self.assertEqual(self.gate(is_corporate=1)["route"], "Line Manager")
		self.assertEqual(self.gate(shift_category="Operations")["route"], "Supervisor")
		self.assertEqual(self.gate(shift_category="T4")["route"], "T4 Admin")
		self.assertTrue(self.gate()["valid"])

	def test_missing_letter_or_shift_category_is_sent_back(self):
		self.assertFalse(self.gate(resignation_withdrawal_letter=None)["valid"])
		self.assertFalse(self.gate(shift_category=None)["valid"])

	def test_missing_supervisor_is_sent_back_unless_t4(self):
		self.assertFalse(self.gate(supervisor=None)["valid"])
		self.assertFalse(self.gate(supervisor=None, is_corporate=1)["valid"])
		self.assertTrue(self.gate(supervisor=None, shift_category="T4")["valid"])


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
