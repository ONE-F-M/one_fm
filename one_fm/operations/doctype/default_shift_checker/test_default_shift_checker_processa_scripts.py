# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script the Default Shift Checker Lifecycle process runs as a script task.

The script lives on the site and moves between sites with the process export, so its body
is mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted
from the reviewed one. The body replaces the removed DefaultShiftChecker.on_submit and
update_employee_shift_details.
"""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

SCRIPTS = {
	"Apply Default Shift Checker Action": """# Runs after the Site Supervisor completes the review of a Default Shift Checker. Applies the
# chosen Action Type to the Employee: the same field map the checker used on submit, saved as
# the acting user. No Changes Made and Update Employee's Roster change nothing and count as
# applied. A Shift Allocation Update needs a New Shift or a New Operations Role. result["applied"]
# tells the process whether to submit the checker; a failure is logged and shown, never raised.
NO_CHANGE = ("", "No Changes Made", "Update Employee's Roster")

UPDATES = {
	"Mark Employee as Day Off Reliever": {"custom_is_reliever": 1, "custom_is_weekend_reliever": 0},
	"Mark Employee as Weekend Reliever": {"custom_is_reliever": 0, "custom_is_weekend_reliever": 1},
	"UnMark Employee as Day Off Reliever": {"custom_is_reliever": 0},
	"UnMark Employee as Weekend Reliever": {"custom_is_weekend_reliever": 0},
}

action = doc.action_type or ""
updates = None
result["applied"] = False

if action in NO_CHANGE:
	result["applied"] = True
elif action == "Shift Allocation Update":
	updates = {}
	if doc.new_shift_allocation:
		updates["shift"] = doc.new_shift_allocation
	if doc.new_operations_role_allocation:
		updates["custom_operations_role_allocation"] = doc.new_operations_role_allocation
	if not updates:
		frappe.msgprint(frappe._("Set a New Shift or a New Operations Role before completing a Shift Allocation Update."), indicator="orange")
elif action in UPDATES:
	updates = UPDATES[action]
else:
	frappe.msgprint(frappe._("Action Type {0} is not recognised.").format(action), indicator="orange")

if updates:
	try:
		employee = frappe.get_doc("Employee", doc.employee)
		changes = {field: value for field, value in updates.items() if employee.get(field) != value}
		if changes:
			employee.update(changes)
			employee.save()
		result["applied"] = True
	except Exception:
		frappe.log_error(title="Default Shift Checker action failed for " + (doc.name or ""), message=frappe.get_traceback())
		frappe.msgprint(frappe._("The Employee {0} could not be updated. The error is in the Error Log.").format(doc.employee), indicator="orange")
\"\"\",
}

SCRIPT = "Apply Default Shift Checker Action"


class FakeEmployee:
	"""Stands in for the Employee document so no real employee is touched."""

	def __init__(self, **values):
		self.values = dict(values)
		self.save = MagicMock()

	def get(self, field, default=None):
		return self.values.get(field, default)

	def update(self, changes):
		self.values.update(changes)


def run(doc, employee):
	"""Run the script the way the Processa engine does; return the result and the msgprint mock."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": {},
		"result": result,
		"context_doctype": "Default Shift Checker",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	with patch("frappe.get_doc", return_value=employee), patch("frappe.msgprint") as msgprint:
		exec(SCRIPTS[SCRIPT], namespace)
	return result, msgprint


def checker(action_type, **kw):
	values = {
		"name": "TEST-DSC-1",
		"employee": "HR-EMP-TEST",
		"action_type": action_type,
		"new_shift_allocation": None,
		"new_operations_role_allocation": None,
	}
	values.update(kw)
	return frappe._dict(values)


def employee():
	return FakeEmployee(shift="Old Shift", custom_operations_role_allocation="Old Role",
		custom_is_reliever=0, custom_is_weekend_reliever=0)


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestApplyDefaultShiftCheckerAction(FrappeTestCase):
	def test_shift_allocation_update_sets_shift_and_role(self):
		emp = employee()
		result, _ = run(checker("Shift Allocation Update", new_shift_allocation="New Shift",
			new_operations_role_allocation="New Role"), emp)
		self.assertTrue(result["applied"])
		self.assertEqual(emp.values["shift"], "New Shift")
		self.assertEqual(emp.values["custom_operations_role_allocation"], "New Role")
		emp.save.assert_called_once()

	def test_mark_day_off_reliever(self):
		emp = employee()
		emp.values["custom_is_weekend_reliever"] = 1
		result, _ = run(checker("Mark Employee as Day Off Reliever"), emp)
		self.assertTrue(result["applied"])
		self.assertEqual((emp.values["custom_is_reliever"], emp.values["custom_is_weekend_reliever"]), (1, 0))
		emp.save.assert_called_once()

	def test_mark_weekend_reliever(self):
		emp = employee()
		emp.values["custom_is_reliever"] = 1
		result, _ = run(checker("Mark Employee as Weekend Reliever"), emp)
		self.assertTrue(result["applied"])
		self.assertEqual((emp.values["custom_is_reliever"], emp.values["custom_is_weekend_reliever"]), (0, 1))
		emp.save.assert_called_once()

	def test_unmark_day_off_reliever_leaves_the_weekend_flag(self):
		emp = employee()
		emp.values.update(custom_is_reliever=1, custom_is_weekend_reliever=1)
		result, _ = run(checker("UnMark Employee as Day Off Reliever"), emp)
		self.assertTrue(result["applied"])
		self.assertEqual((emp.values["custom_is_reliever"], emp.values["custom_is_weekend_reliever"]), (0, 1))
		emp.save.assert_called_once()

	def test_unmark_weekend_reliever_leaves_the_day_off_flag(self):
		emp = employee()
		emp.values.update(custom_is_reliever=1, custom_is_weekend_reliever=1)
		result, _ = run(checker("UnMark Employee as Weekend Reliever"), emp)
		self.assertTrue(result["applied"])
		self.assertEqual((emp.values["custom_is_reliever"], emp.values["custom_is_weekend_reliever"]), (1, 0))
		emp.save.assert_called_once()

	def test_no_changes_made_and_roster_update_leave_the_employee_alone(self):
		for action in ("No Changes Made", "Update Employee's Roster"):
			emp = employee()
			before = dict(emp.values)
			result, _ = run(checker(action, new_shift_allocation="New Shift"), emp)
			self.assertTrue(result["applied"], action)
			self.assertEqual(emp.values, before, action)
			emp.save.assert_not_called()

	def test_shift_allocation_update_without_a_target_is_not_applied(self):
		emp = employee()
		before = dict(emp.values)
		result, msgprint = run(checker("Shift Allocation Update"), emp)
		self.assertFalse(result["applied"])
		msgprint.assert_called_once()
		self.assertEqual(emp.values, before)
		emp.save.assert_not_called()

	def test_a_failing_save_is_logged_not_raised(self):
		emp = employee()
		emp.save.side_effect = frappe.ValidationError("bad")
		with patch("frappe.log_error") as log_error:
			result, msgprint = run(checker("Mark Employee as Day Off Reliever"), emp)
		self.assertFalse(result["applied"])
		log_error.assert_called_once()
		msgprint.assert_called_once()

	def test_a_rerun_is_safe(self):
		emp = employee()
		doc = checker("Shift Allocation Update", new_shift_allocation="New Shift")
		first, _ = run(doc, emp)
		after_first = dict(emp.values)
		second, _ = run(doc, emp)
		self.assertTrue(first["applied"] and second["applied"])
		self.assertEqual(emp.values, after_first)
		emp.save.assert_called_once()
