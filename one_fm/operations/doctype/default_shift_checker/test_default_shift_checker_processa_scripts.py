# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script the Default Shift Checker Lifecycle process runs as a script task.

The script lives on the site and moves between sites with the process export, so its body
is mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted
from the reviewed one.
"""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

SCRIPTS = {
	"Apply Default Shift Checker Action": """# Runs when the Site Supervisor completes "Review & Take Action". Applies the Action Type chosen on the
# form to the Employee, as the checker's submit did. Never throws: missing inputs or a failed Employee
# save send the task back with a message, and the checker is not submitted.
doc.reload()
updates_by_action = {
	"Shift Allocation Update": {
		"shift": doc.new_shift_allocation,
		"custom_operations_role_allocation": doc.new_operations_role_allocation,
	},
	"Mark Employee as Day Off Reliever": {"custom_is_reliever": 1, "custom_is_weekend_reliever": 0},
	"Mark Employee as Weekend Reliever": {"custom_is_reliever": 0, "custom_is_weekend_reliever": 1},
	"UnMark Employee as Day Off Reliever": {"custom_is_reliever": 0},
	"UnMark Employee as Weekend Reliever": {"custom_is_weekend_reliever": 0},
}
# "No Changes Made" and "Update Employee's Roster" (fixed on the roster) leave the Employee as it is.
message = ""
if doc.action_type == "Shift Allocation Update" and not (doc.new_shift_allocation and doc.new_operations_role_allocation):
	message = frappe._("Set New Shift Allocation and New Operations Role Allocation before you complete a Shift Allocation Update.")
elif doc.action_type in updates_by_action:
	try:
		employee = frappe.get_doc("Employee", doc.employee)
		employee.update(updates_by_action[doc.action_type])
		employee.save()
	except Exception as error:
		message = frappe._("Employee {0} could not be updated: {1}").format(doc.employee, error)

result["applied"] = not message
result["message"] = message
""",
}

SCRIPT = "Apply Default Shift Checker Action"


class FakeEmployee:
	"""Stands in for the Employee document so no real employee is touched."""

	def __init__(self, **values):
		self.values = dict(values)
		self.save = MagicMock()

	def update(self, changes):
		self.values.update(changes)


def checker(action_type, **values):
	doc = frappe._dict(
		name="TEST-DSC-1",
		employee="HR-EMP-TEST",
		action_type=action_type,
		new_shift_allocation=None,
		new_operations_role_allocation=None,
	)
	doc.update(values)
	doc.reload = lambda: None
	return doc


def employee(**values):
	fields = dict(
		shift="Old Shift",
		custom_operations_role_allocation="Old Role",
		custom_is_reliever=0,
		custom_is_weekend_reliever=0,
	)
	fields.update(values)
	return FakeEmployee(**fields)


def run(doc, emp):
	"""Run the script the way the Processa engine does and return its result."""
	result = {}
	with patch("frappe.get_doc", return_value=emp):
		exec(SCRIPTS[SCRIPT], {"frappe": frappe, "doc": doc, "task_data": {}, "result": result, "bpmn_id": "test"})
	return result


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is not None:
				self.assertEqual(saved.strip(), body.strip(), name)


class TestApplyDefaultShiftCheckerAction(FrappeTestCase):
	def assert_applied(self, action, emp, expected, **values):
		result = run(checker(action, **values), emp)
		self.assertTrue(result["applied"], action)
		self.assertEqual(result["message"], "")
		for field, value in expected.items():
			self.assertEqual(emp.values[field], value, field)
		emp.save.assert_called_once()

	def test_shift_allocation_update_sets_shift_and_role(self):
		self.assert_applied(
			"Shift Allocation Update",
			employee(),
			{"shift": "New Shift", "custom_operations_role_allocation": "New Role"},
			new_shift_allocation="New Shift",
			new_operations_role_allocation="New Role",
		)

	def test_mark_day_off_reliever(self):
		self.assert_applied(
			"Mark Employee as Day Off Reliever",
			employee(custom_is_weekend_reliever=1),
			{"custom_is_reliever": 1, "custom_is_weekend_reliever": 0},
		)

	def test_mark_weekend_reliever(self):
		self.assert_applied(
			"Mark Employee as Weekend Reliever",
			employee(custom_is_reliever=1),
			{"custom_is_reliever": 0, "custom_is_weekend_reliever": 1},
		)

	def test_unmark_day_off_reliever_leaves_the_weekend_flag(self):
		self.assert_applied(
			"UnMark Employee as Day Off Reliever",
			employee(custom_is_reliever=1, custom_is_weekend_reliever=1),
			{"custom_is_reliever": 0, "custom_is_weekend_reliever": 1},
		)

	def test_unmark_weekend_reliever_leaves_the_day_off_flag(self):
		self.assert_applied(
			"UnMark Employee as Weekend Reliever",
			employee(custom_is_reliever=1, custom_is_weekend_reliever=1),
			{"custom_is_reliever": 1, "custom_is_weekend_reliever": 0},
		)

	def test_no_changes_made_and_roster_update_leave_the_employee_alone(self):
		for action in ("No Changes Made", "Update Employee's Roster"):
			emp = employee()
			before = dict(emp.values)
			result = run(checker(action, new_shift_allocation="New Shift"), emp)
			self.assertTrue(result["applied"], action)
			self.assertEqual(emp.values, before, action)
			emp.save.assert_not_called()

	def test_shift_allocation_update_needs_both_new_values(self):
		for values in ({}, {"new_shift_allocation": "New Shift"}, {"new_operations_role_allocation": "New Role"}):
			emp = employee()
			before = dict(emp.values)
			result = run(checker("Shift Allocation Update", **values), emp)
			self.assertFalse(result["applied"], values)
			self.assertTrue(result["message"], values)
			self.assertEqual(emp.values, before, values)
			emp.save.assert_not_called()

	def test_a_failing_save_is_reported_not_raised(self):
		emp = employee()
		emp.save.side_effect = frappe.ValidationError("bad")
		result = run(checker("Mark Employee as Day Off Reliever"), emp)
		self.assertFalse(result["applied"])
		self.assertIn("bad", result["message"])

	def test_a_rerun_is_safe(self):
		emp = employee()
		doc = checker("Shift Allocation Update", new_shift_allocation="New Shift", new_operations_role_allocation="New Role")
		first = run(doc, emp)
		after_first = dict(emp.values)
		second = run(doc, emp)
		self.assertTrue(first["applied"] and second["applied"])
		self.assertEqual(emp.values, after_first)
