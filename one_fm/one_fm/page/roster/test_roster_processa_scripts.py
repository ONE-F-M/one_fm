"""WI-004949: the Server Script sources behind the Roster page's Employee Schedule Generator map.

The scripts run in a namespace of frappe, doc, task_data, result and bpmn_id. These tests run
each source file exactly as written, against a stand-in for frappe.db, so they need no data and
prove what the script deletes. They also hold the sources to the script validator's rules.
"""

import json
import os
import types
import unittest
from unittest.mock import MagicMock

import frappe

SCRIPT_DIR = os.path.join(os.path.dirname(__file__), "processa_scripts")
SCRIPTS = ["roster_unschedule_staff.py"]
FORBIDDEN = ("pandas", "ignore_permissions", "frappe.flags", "frappe.get_attr", "f\"\"\"", "f\"DELETE")


def read_script(name):
	with open(os.path.join(SCRIPT_DIR, name)) as handle:
		return handle.read()


def run_script(name, data):
	"""Run a script source the way the engine does and return (result, db)."""
	db = MagicMock()
	fake_frappe = types.SimpleNamespace(
		parse_json=frappe.parse_json, utils=frappe.utils, throw=frappe.throw, db=db
	)
	result = {}
	namespace = {"frappe": fake_frappe, "doc": None, "task_data": {"data": json.dumps(data)}, "result": result, "bpmn_id": "x"}
	exec(compile(read_script(name), name, "exec"), namespace)  # nosec - the repo's own source file
	return result, db


class TestScriptRules(unittest.TestCase):
	def test_sources_follow_the_script_validator(self):
		for name in SCRIPTS:
			source = read_script(name)
			for word in FORBIDDEN:
				self.assertNotIn(word, source, f"{name} uses {word}")
			self.assertIn("except Exception as e:\n    frappe.throw(str(e))", source, name)


class TestUnscheduleStaffScript(unittest.TestCase):
	script = "roster_unschedule_staff.py"

	def test_selected_days_delete_one_row_each_with_bound_filters(self):
		employees = [{"employee": "EMP-1", "date": "2026-12-01"}, {"employee": "EMP-1", "date": "2026-12-02"}]
		result, db = run_script(self.script, {
			"employees": json.dumps(employees), "roster_type": "Basic", "selected_days_only": 1,
		})
		self.assertEqual(db.delete.call_count, 2)
		db.delete.assert_any_call(
			"Employee Schedule",
			{"employee": "EMP-1", "date": "2026-12-01", "roster_type": ["in", ["Basic", "Over-Time"]]},
		)
		self.assertEqual(result["message"], "Staff(s) unscheduled successfully")

	def test_other_roster_types_delete_only_themselves(self):
		employees = [{"employee": "EMP-1", "date": "2026-12-01"}]
		_, db = run_script(self.script, {
			"employees": json.dumps(employees), "roster_type": "Over-Time", "selected_days_only": 1,
		})
		db.delete.assert_called_once_with(
			"Employee Schedule", {"employee": "EMP-1", "date": "2026-12-01", "roster_type": "Over-Time"}
		)

	def test_never_end_is_one_delete_from_the_start_date(self):
		employees = [
			{"employee": "EMP-1", "date": "2026-12-03"},
			{"employee": "EMP-2", "date": "2026-12-03"},
			{"employee": "EMP-1", "date": "2026-12-04"},
			{"employee": "EMP-3", "date": "2026-11-01"},
		]
		_, db = run_script(self.script, {
			"employees": json.dumps(employees), "roster_type": "Basic", "start_date": "2026-12-03", "never_end": 1,
		})
		db.delete.assert_called_once_with(
			"Employee Schedule",
			{"employee": ["in", ["EMP-1", "EMP-2"]], "date": [">=", "2026-12-03"], "roster_type": ["in", ["Basic", "Over-Time"]]},
		)

	def test_an_end_date_covers_every_employee_on_every_day(self):
		employees = [{"employee": "EMP-1", "date": "2026-12-01"}, {"employee": "EMP-2", "date": "2026-12-01"}]
		_, db = run_script(self.script, {
			"employees": json.dumps(employees), "roster_type": "Basic", "start_date": "2026-12-01", "end_date": "2026-12-03",
		})
		self.assertEqual(db.delete.call_count, 6)

	def test_no_employees_is_refused_and_nothing_deleted(self):
		with self.assertRaises(frappe.ValidationError):
			run_script(self.script, {"employees": "[]", "roster_type": "Basic", "start_date": "2026-12-01"})

	def test_no_start_date_without_selected_days_is_refused(self):
		employees = [{"employee": "EMP-1", "date": "2026-12-01"}]
		with self.assertRaises(frappe.ValidationError):
			run_script(self.script, {"employees": json.dumps(employees), "roster_type": "Basic"})
