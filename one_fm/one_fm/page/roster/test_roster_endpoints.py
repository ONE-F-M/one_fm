# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""The Roster page endpoints keep their gates and response() and start the generator map."""

import json
from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.page.roster import roster

GENERATOR = roster.ROSTER_GENERATOR_MODEL
CELLS = json.dumps([{"employee": "HR-EMP-TEST", "date": "2030-01-07"}])

# endpoint, arguments, request_kind, success message
ENDPOINTS = (
	(roster.schedule_staff, dict(employees=CELLS, shift="S", operations_role="R", otRoster="false", start_date="2030-01-07", project_end_date=0), "Schedule Staff", "success"),
	(roster.schedule_overtime, dict(employees=CELLS, shift="S", operations_role="R", start_date="2030-01-07"), "Schedule Overtime", "success"),
	(roster.dayoff, dict(employees=CELLS, selected_dates=1), "Day Off", "success"),
	(roster.unschedule_staff, dict(employees=CELLS, roster_type="Basic", start_date="2030-01-07"), "Unschedule", "Success"),
	(roster.suspend_employee_action, dict(employees=CELLS, selected_dates=1), "Suspend", "Success"),
	(roster.update_others_schedule, dict(employees=CELLS, day_off_ot=1, category="Client Event"), "Others", "success"),
)


class TestRosterEndpoints(FrappeTestCase):
	def setUp(self):
		frappe.local.response = frappe._dict()
		for gate in ("check_site_roster_permission", "check_employee_roster_permission"):
			mock.patch.object(roster, gate).start()
		mock.patch.object(roster, "get_current_user_details", return_value=("u", ["Operations Manager"], None)).start()
		self.addCleanup(mock.patch.stopall)

	def test_each_endpoint_starts_its_kind_and_keeps_its_response(self):
		for endpoint, kwargs, kind, message in ENDPOINTS:
			with self.subTest(endpoint=endpoint.__name__), mock.patch.object(
				roster, "run_roster_action", return_value=frappe._dict(updated_count=2)
			) as action:
				frappe.local.response = frappe._dict()
				endpoint(**kwargs)
				self.assertEqual(action.call_args.args[0], kind)
				self.assertEqual(frappe.local.response["message"], message)

	def test_others_reports_the_updated_count(self):
		with mock.patch.object(roster, "run_roster_action", return_value=frappe._dict(updated_count=3)):
			roster.update_others_schedule(CELLS, 1, "Client Event")
		self.assertIn("for 3 schedule(s)", frappe.local.response["data"]["message"])

	def test_an_error_rolls_back_and_answers_error(self):
		for endpoint, kwargs, kind, message in ENDPOINTS:
			with self.subTest(endpoint=endpoint.__name__), mock.patch.object(
				roster, "run_roster_action", side_effect=frappe.ValidationError("refused")
			), mock.patch.object(frappe.db, "rollback") as rollback:
				frappe.local.response = frappe._dict()
				endpoint(**kwargs)
				rollback.assert_called()
				self.assertEqual(frappe.local.response["message"].lower(), "error")

	def test_a_user_without_roster_permission_is_refused_before_the_map_starts(self):
		mock.patch.object(roster, "check_employee_roster_permission", side_effect=frappe.ValidationError("read-only")).start()
		with mock.patch.object(roster, "run_roster_action") as action, mock.patch.object(frappe.db, "rollback"):
			roster.unschedule_staff(CELLS, "Basic", "2030-01-07")
		action.assert_not_called()
		self.assertEqual(frappe.local.response["message"], "Error")

	def test_al_overtime_still_reaches_the_dialog_as_its_exception(self):
		with mock.patch.object(roster, "check_al_relief_permission"), mock.patch.object(
			roster, "run_roster_action", return_value=frappe._dict(overtime_conflict="Has overtime")
		):
			with self.assertRaises(roster.AnnualLeaveReliefOvertimeError):
				roster.assign_annual_leave_reliever("E", "L", "2030-01-07", "2030-01-08", "R")

	def test_al_relief_returns_the_scripts_result(self):
		relief = {"schedules": ["ES-1"], "deleted_overtime": []}
		with mock.patch.object(roster, "check_al_relief_permission"), mock.patch.object(
			roster, "run_roster_action", return_value=frappe._dict(al_relief=relief)
		):
			self.assertEqual(roster.assign_annual_leave_reliever("E", "L", "2030-01-07", "2030-01-08", "R"), relief)

	def test_al_relief_needs_a_roster_role(self):
		with mock.patch("frappe.get_roles", return_value=["Employee"]), mock.patch.object(roster, "run_roster_action") as action:
			with self.assertRaises(frappe.PermissionError):
				roster.assign_annual_leave_reliever("E", "L", "2030-01-07", "2030-01-08", "R")
		action.assert_not_called()

	def test_unschedule_is_not_open_to_guests_and_schedule_leave_is_gone(self):
		self.assertNotIn(roster.unschedule_staff, frappe.guest_methods)
		self.assertFalse(hasattr(roster, "schedule_leave"))


class TestRunRosterAction(FrappeTestCase):
	def setUp(self):
		if not frappe.db.exists("BPMN Process Model", GENERATOR):
			self.skipTest(f"{GENERATOR} is not imported on this site")

	def instances(self):
		return frappe.db.count("BPMN Process Instance", {"process_model": GENERATOR})

	def test_a_refused_request_leaves_no_schedule_and_no_instance(self):
		before = self.instances()
		frappe.local.response = frappe._dict()
		roster.unschedule_staff(json.dumps([]), "Basic", "2030-01-07")
		self.assertEqual(frappe.local.response["message"], "Error")
		self.assertIn("Employees must be selected", frappe.local.response.get("error") or "")
		self.assertEqual(self.instances(), before)

	def test_the_result_is_the_last_completed_task_of_this_instance(self):
		with mock.patch("processa.processa_engine.instances.starting.start_process", return_value={"instance": "NO-SUCH"}):
			self.assertEqual(roster.run_roster_action("Others", {}), {})
