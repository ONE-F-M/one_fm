# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script the Employee Resignation Date Adjustment controller runs outside its map.

The script lives on the site and moves between sites with the process export, so its body is
mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted from the
reviewed one. Only Check Submit is mirrored: the controller runs it; the other map scripts are covered
by the end-to-end run of the map.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, today

CHECK_SUBMIT = "Resignation Date Adjustment — Check Submit"

SCRIPTS = {
	CHECK_SUBMIT: '''# Gate after "Submit for Review". Read-only: never throws, sets result["valid"] and the route after the supervisor.
# The date rules are defined once here: the controller's validate runs date_change_allowed() on insert and
# date_errors() on save through one_fm.one_fm.processa_rules, so the owner edits them in this script only.

# The employee may ask for a date change only while the resignation waits for its first approver.
FIRST_REVIEW_STATES = ("Pending Line Manager", "Pending Supervisor", "Pending T4 Admin")
# After that, only these roles may raise one.
DATE_CHANGE_ROLES = ("HR Manager", "HR User", "System Manager")


def date_change_allowed(employee_resignation, roles):
	if not employee_resignation or set(DATE_CHANGE_ROLES) & set(roles):
		return True
	return frappe.db.get_value("Employee Resignation", employee_resignation, "workflow_state") in FIRST_REVIEW_STATES


def date_errors(adjustment_type, new, current):
	"""An Extension must move the Relieving Date later, a Reduction earlier but not into the past."""
	new = frappe.utils.getdate(new)
	current = frappe.utils.getdate(current)
	errors = []
	if adjustment_type == "Reduction":
		if new >= current:
			errors.append("For a Reduction, the New Relieving Date must be before the current Relieving Date ({0}).".format(frappe.utils.formatdate(current)))
		if new < frappe.utils.getdate(frappe.utils.today()):
			errors.append("The New Relieving Date cannot be in the past.")
	elif new <= current:
		errors.append("For an Extension, the New Relieving Date must be after the current Relieving Date ({0}).".format(frappe.utils.formatdate(current)))
	return errors


if bpmn_id:
	errors = []
	current = frappe.db.get_value("Employee Resignation", doc.employee_resignation, "relieving_date") if doc.employee_resignation else None

	if not doc.extended_relieving_date:
		errors.append("New Relieving Date is mandatory before submitting this request for review.")
	elif current:
		errors += date_errors(doc.adjustment_type, doc.extended_relieving_date, current)

	# Workflow conditions on Pending Supervisor -> Approve / Submit for Approval
	if doc.is_corporate:
		route = "Corporate"
	elif doc.shift_category in ("T4", "Operations"):
		route = doc.shift_category
	else:
		route = ""
		errors.append("Resignation {0} has no Shift Category (Operations or T4). Ask HR to set it, then submit again.".format(doc.employee_resignation))

	# The next task (Line Manager Approval or Supervisor Review) is assigned to the supervisor field.
	if not doc.supervisor:
		errors.append("Employee {0} has no supervisor (Reports To). Ask HR to set it, then submit again.".format(doc.employee))

	result["route"] = route
	result["valid"] = not errors
	if errors:
		message = "This date adjustment needs fixing before it can move on:<br>" + "<br>".join("- " + frappe.utils.escape_html(e) for e in errors)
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


class TestDateRules(FrappeTestCase):
	def test_extension_must_move_the_date_later(self):
		date_errors = rules()["date_errors"]
		self.assertEqual(date_errors("Extension", add_days(today(), 40), add_days(today(), 30)), [])
		self.assertIn("For an Extension", date_errors("Extension", add_days(today(), 30), add_days(today(), 30))[0])

	def test_reduction_must_move_the_date_earlier_but_not_into_the_past(self):
		date_errors = rules()["date_errors"]
		self.assertEqual(date_errors("Reduction", add_days(today(), 10), add_days(today(), 30)), [])
		self.assertIn("For a Reduction", date_errors("Reduction", add_days(today(), 40), add_days(today(), 30))[0])
		self.assertIn("cannot be in the past", date_errors("Reduction", add_days(today(), -1), add_days(today(), 30))[0])

	def test_date_change_window(self):
		allowed = rules()["date_change_allowed"]
		with patch.object(frappe.db, "get_value", return_value="Pending Supervisor"):
			self.assertTrue(allowed("HR-RES-1", ["Employee"]))
		with patch.object(frappe.db, "get_value", return_value="Pending Project Manager"):
			self.assertFalse(allowed("HR-RES-1", ["Employee"]))
			self.assertTrue(allowed("HR-RES-1", ["HR User"]))


class TestCheckSubmitGate(FrappeTestCase):
	def gate(self, **fields):
		doc = frappe._dict(
			name="HR-ERE-1", employee_resignation="HR-RES-1", adjustment_type="Extension",
			extended_relieving_date=add_days(today(), 40), is_corporate=0, shift_category="Operations",
			employee="HR-EMP-1", supervisor="sup@example.com",
		)
		doc.update(fields)
		doc.add_comment = lambda *args: None
		with patch.object(frappe.db, "get_value", return_value=getdate(add_days(today(), 30))), patch.object(frappe, "msgprint"):
			return rules(doc, bpmn_id="check_submit")["result"]

	def test_each_route(self):
		self.assertEqual(self.gate(is_corporate=1)["route"], "Corporate")
		self.assertEqual(self.gate(shift_category="Operations")["route"], "Operations")
		self.assertEqual(self.gate(shift_category="T4")["route"], "T4")
		self.assertTrue(self.gate()["valid"])

	def test_missing_date_wrong_direction_or_shift_category_is_sent_back(self):
		self.assertFalse(self.gate(extended_relieving_date=None)["valid"])
		self.assertFalse(self.gate(extended_relieving_date=add_days(today(), 20))["valid"])
		self.assertFalse(self.gate(shift_category=None)["valid"])

	def test_missing_supervisor_is_sent_back(self):
		self.assertFalse(self.gate(supervisor=None)["valid"])
