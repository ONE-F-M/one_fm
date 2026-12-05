"""WI-004949: run_roster_action and the thin unschedule_staff endpoint."""

import json
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.page.roster import roster

START = "processa.api.instances.start_process"


class TestRunRosterAction(FrappeTestCase):
	def _run(self, started="INST-1", log=None, model="MODEL-1"):
		get_all = MagicMock(return_value=[] if log is None else log)
		with patch.object(frappe.db, "get_value", return_value=model), patch(START, return_value=started) as start, patch.object(
			frappe, "get_all", get_all
		):
			outcome = roster.run_roster_action("unschedule_staff", {"a": 1})
		return outcome, start, get_all

	def test_starts_the_map_and_reads_its_own_last_completed_row(self):
		outcome, start, get_all = self._run(log=[{"result": json.dumps({"message": "ok"})}])
		self.assertEqual(outcome.message, "ok")
		args, kwargs = start.call_args
		self.assertEqual(args, ("MODEL-1",))
		self.assertEqual(json.loads(kwargs["initial_data"]), {"request_kind": "unschedule_staff", "data": {"a": 1}})
		_, log_kwargs = get_all.call_args
		self.assertEqual(log_kwargs["filters"]["instance_name"], "INST-1")
		self.assertEqual(log_kwargs["filters"]["status"], "Completed")
		self.assertEqual(log_kwargs["order_by"], "creation desc")
		self.assertEqual(log_kwargs["limit"], 1)

	def test_no_active_map_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self._run(model=None)

	def test_no_completed_row_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self._run(log=[])


class TestUnscheduleStaffEndpoint(FrappeTestCase):
	employees = json.dumps([{"employee": "EMP-1", "date": "2026-12-01"}])

	def test_it_is_not_open_to_guests(self):
		self.assertNotIn(roster.unschedule_staff, frappe.guest_methods)

	def test_success_goes_through_the_map(self):
		with patch.object(roster, "check_employee_roster_permission"), patch.object(
			roster, "run_roster_action", return_value=frappe._dict(message="done")
		) as run, patch.object(roster, "update_roster"), patch.object(roster, "response") as respond:
			roster.unschedule_staff(self.employees, "Basic", selected_days_only=1)
		self.assertEqual(run.call_args[0][0], "unschedule_staff")
		self.assertEqual(respond.call_args[0][:2], ("Success", 200))

	def test_a_failure_rolls_back_before_the_error_response(self):
		order = []
		with patch.object(roster, "check_employee_roster_permission"), patch.object(
			roster, "run_roster_action", side_effect=frappe.ValidationError("boom")
		), patch.object(frappe.db, "rollback", side_effect=lambda *a, **k: order.append("rollback")), patch.object(
			roster, "response", side_effect=lambda *a, **k: order.append("response")
		):
			roster.unschedule_staff(self.employees, "Basic", selected_days_only=1)
		self.assertEqual(order, ["rollback", "response"])
