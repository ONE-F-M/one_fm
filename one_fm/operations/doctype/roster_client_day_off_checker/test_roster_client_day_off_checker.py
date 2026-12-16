# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.operations.doctype.roster_client_day_off_checker.roster_client_day_off_checker import (
	check_roster_client_day_off,
	create_or_update_cdo_checker,
	get_client_post_off_counts,
	get_take_action_data,
)

MODULE = "one_fm.operations.doctype.roster_client_day_off_checker.roster_client_day_off_checker"


class StubChecker(frappe._dict):
	"""Stand-in for the checker document.

	A module-level class rather than a _dict carrying a lambda: Frappe pickles values it
	caches, and a locally defined lambda cannot be pickled.
	"""

	def check_permission(self, *args, **kwargs):
		return None


class TestRosterClientDayOffChecker(FrappeTestCase):
	pass


RULE_NAMES = (
	"Roster Client Day Off Checker - Site Supervisor",
	"Roster Client Day Off Checker - Project Manager",
)


class TestMoveAssignmentToProcessa(FrappeTestCase):
	"""The Processa map assigns the checker, so the two Assignment Rules go."""

	def _create_rule(self, name, field):
		frappe.get_doc(
			{
				"doctype": "Assignment Rule",
				"name": name,
				"document_type": "Roster Client Day Off Checker",
				"priority": 1,
				"disabled": 0,
				"description": "Test rule",
				"assign_condition": 'status in ("Pending", "Overdue")',
				"unassign_condition": 'status == "Cancelled"',
				"close_condition": 'status == "Completed"',
				"rule": "Based on Field",
				"field": field,
				"assignment_days": [
					{"day": day}
					for day in (
						"Sunday",
						"Monday",
						"Tuesday",
						"Wednesday",
						"Thursday",
						"Friday",
						"Saturday",
					)
				],
			}
		).insert(ignore_permissions=True)

	def _run_patch(self):
		from one_fm.patches.v15_0.move_roster_client_day_off_checker_assignment_to_processa import (
			execute,
		)

		execute()

	def test_patch_removes_both_assignment_rules(self):
		for name in RULE_NAMES:
			frappe.delete_doc("Assignment Rule", name, ignore_missing=True, ignore_permissions=True)
		self._create_rule(RULE_NAMES[0], "site_supervisor_user")
		self._create_rule(RULE_NAMES[1], "project_manager_user")
		for name in RULE_NAMES:
			self.assertTrue(frappe.db.exists("Assignment Rule", name))

		self._run_patch()

		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))
		self.assertFalse(
			frappe.db.exists("Assignment Rule", {"document_type": "Roster Client Day Off Checker"})
		)

	def test_patch_does_not_raise_when_rules_are_already_gone(self):
		for name in RULE_NAMES:
			frappe.delete_doc("Assignment Rule", name, ignore_missing=True, ignore_permissions=True)

		self._run_patch()
		self._run_patch()

		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))


class TestTakeActionData(FrappeTestCase):
	"""
	WI-001690: Take Action opens the roster pre-filtered by employee, project, site, shift
	and role. The checker document and Employee lookup are stubbed so the filter
	resolution is tested without Employee/Operations fixtures.
	"""

	def _checker(self, **overrides):
		doc = StubChecker(
			{
				"name": "OPR-RCDOC-TEST",
				"employee": "EMP-TEST-0001",
				"employee_id": "EMPID-1",
				"employee_name": "Test Worker",
				"project_allocation": "Project A",
				"site_allocation": "Site A",
				"shift_allocation": "Shift A",
				"date": "2026-07-11",
			}
		)
		doc.update(overrides)
		return doc

	def _employee(self, **overrides):
		employee = frappe._dict(
			{
				"project": "Employee Project",
				"site": "Employee Site",
				"shift": "Employee Shift",
				"custom_operations_role_allocation": "Role A",
				"employee_id": "EMPID-FALLBACK",
				"employee_name": "Fallback Name",
			}
		)
		employee.update(overrides)
		return employee

	def _run(self, checker=None, employee="default"):
		employee_value = self._employee() if employee == "default" else employee
		with patch(f"{MODULE}.frappe.get_doc", return_value=checker or self._checker()):
			with patch(f"{MODULE}.frappe.db.get_value", return_value=employee_value):
				return get_take_action_data("OPR-RCDOC-TEST")

	def test_every_filter_the_ac_asks_for_is_returned(self):
		params = self._run()["params"]

		# AC: Employee Name & ID, Project, Site, Shift, Role
		self.assertEqual(params["employee_id"], "EMPID-1")
		self.assertEqual(params["employee_name"], "Test Worker")
		self.assertEqual(params["project"], "Project A")
		self.assertEqual(params["site"], "Site A")
		self.assertEqual(params["shift"], "Shift A")
		self.assertEqual(params["operations_role"], "Role A")

	def test_redirects_to_the_roster(self):
		result = self._run()

		self.assertEqual(result["path"], "/app/roster")
		# These two open the right view; the rest are read by setup_staff_filters().
		self.assertEqual(result["params"]["main_view"], "roster")
		self.assertEqual(result["params"]["sub_view"], "roster")

	def test_calendar_opens_on_the_checker_month(self):
		params = self._run()["params"]

		self.assertEqual(params["year"], "2026")
		self.assertEqual(params["month"], "7")

	def test_allocations_fall_back_to_the_employee_record(self):
		# The checker stores allocations as free text and they can be blank. The Employee
		# record is the fallback, and is the only source for the operations role.
		checker = self._checker(project_allocation="", site_allocation=None, shift_allocation="")
		params = self._run(checker=checker)["params"]

		self.assertEqual(params["project"], "Employee Project")
		self.assertEqual(params["site"], "Employee Site")
		self.assertEqual(params["shift"], "Employee Shift")
		self.assertEqual(params["operations_role"], "Role A")

	def test_employee_identity_falls_back_too(self):
		checker = self._checker(employee_id="", employee_name="")
		params = self._run(checker=checker)["params"]

		self.assertEqual(params["employee_id"], "EMPID-FALLBACK")
		self.assertEqual(params["employee_name"], "Fallback Name")

	def test_missing_employee_record_does_not_raise(self):
		# get_value returns None when the Employee is gone. The button should still open
		# the roster with whatever the checker itself holds rather than erroring.
		params = self._run(employee=None)["params"]

		self.assertEqual(params["project"], "Project A")
		self.assertIsNone(params["operations_role"])

	def test_no_date_falls_back_to_today(self):
		checker = self._checker(date=None)
		params = self._run(checker=checker)["params"]

		today = frappe.utils.getdate(frappe.utils.nowdate())
		self.assertEqual(params["year"], str(today.year))
		self.assertEqual(params["month"], str(today.month))


SHIFT = "Shift A"
ROLE = "Tea Boy"
# Today is Wed 9 Dec 2026, so the window is Sun 6 Dec - Sat 19 Dec 2026.
TODAY = "2026-12-09"
SAT_12 = date(2026, 12, 12)
SUN_13 = date(2026, 12, 13)
MON_14 = date(2026, 12, 14)
FRI_18 = date(2026, 12, 18)
SAT_19 = date(2026, 12, 19)


def make_employee(name, shift=SHIFT, role=ROLE):
	return frappe._dict(
		{
			"name": name,
			"shift": shift,
			"custom_operations_role_allocation": role,
			"site": None,
			"project": None,
		}
	)


class TestClientPostOffExclusion(FrappeTestCase):
	"""
	WI-005330: Client Day Offs on days the employee's own post is Client Post Off are not
	counted. Queries are stubbed so the counting is tested without roster fixtures.
	"""

	def _run(self, employees, cdo_dates, post_off=None, create_side_effect=None):
		"""Run the daily job; return (create_or_update mock, log_error mock)."""
		with patch(f"{MODULE}.nowdate", return_value=TODAY), patch(
			f"{MODULE}.frappe.db.sql", return_value=employees
		), patch(
			f"{MODULE}.get_client_post_off_counts", return_value=post_off or {}
		), patch(
			f"{MODULE}.get_client_day_off_dates", return_value=cdo_dates
		), patch(
			f"{MODULE}.create_or_update_cdo_checker", side_effect=create_side_effect
		) as create, patch(
			f"{MODULE}.frappe.db.commit"
		), patch(
			f"{MODULE}.frappe.db.rollback"
		), patch(
			f"{MODULE}.frappe.log_error"
		) as log_error:
			check_roster_client_day_off()
		return create, log_error

	def _counts_raised(self, create):
		return {call.args[0].name: call.args[3] for call in create.call_args_list}

	def test_no_checker_when_both_days_are_client_post_off(self):
		# AC1: HR-EMP-00159, Client Day Off Sat 12 and Sat 19, post Client Post Off both days
		employee = make_employee("HR-EMP-00159")
		create, _log = self._run(
			[employee],
			{"HR-EMP-00159": [SAT_12, SAT_19]},
			{(SHIFT, ROLE, SAT_12): 1, (SHIFT, ROLE, SAT_19): 1},
		)

		create.assert_not_called()

	def test_two_client_day_offs_on_planned_days_still_raise_with_count_2(self):
		# AC2
		employee = make_employee("EMP-1")
		create, _log = self._run([employee], {"EMP-1": [SUN_13, MON_14]})

		self.assertEqual(self._counts_raised(create), {"EMP-1": 2})
		# Window and reference date are unchanged: Sun 6 Dec to Sat 19 Dec
		args = create.call_args.args
		self.assertEqual(args[1], date(2026, 12, 6))
		self.assertEqual(args[2], date(2026, 12, 19))
		self.assertEqual(args[4], date(2026, 12, 9))

	def test_client_post_off_days_do_not_count_toward_the_limit(self):
		# AC3: 2 on Client Post Off days + 1 on a Planned day counts as 1, so no checker
		employee = make_employee("EMP-1")
		create, _log = self._run(
			[employee],
			{"EMP-1": [SAT_12, SAT_19, SUN_13]},
			{(SHIFT, ROLE, SAT_12): 1, (SHIFT, ROLE, SAT_19): 1},
		)

		create.assert_not_called()

	def test_planned_days_raise_alongside_client_post_off_days(self):
		# AC3: 1 on a Client Post Off day + 2 on Planned days counts as 2
		employee = make_employee("EMP-1")
		create, _log = self._run(
			[employee],
			{"EMP-1": [SAT_12, SUN_13, MON_14]},
			{(SHIFT, ROLE, SAT_12): 1},
		)

		self.assertEqual(self._counts_raised(create), {"EMP-1": 2})

	def test_day_not_counted_when_client_day_offs_do_not_exceed_client_post_off_posts(self):
		# AC4: 5 posts, 3 Client Post Off on Friday, 3 employees on Client Day Off Friday.
		# Each also has a Client Day Off on a Planned day, so a counted Friday would raise.
		employees = [make_employee(f"EMP-{i}") for i in range(3)]
		cdo_dates = {e.name: [FRI_18, SUN_13] for e in employees}
		create, _log = self._run(employees, cdo_dates, {(SHIFT, ROLE, FRI_18): 3})

		create.assert_not_called()

	def test_day_counts_for_everyone_when_client_day_offs_exceed_client_post_off_posts(self):
		# AC5: same setup with 4 employees on Client Day Off that Friday
		employees = [make_employee(f"EMP-{i}") for i in range(4)]
		cdo_dates = {e.name: [FRI_18, SUN_13] for e in employees}
		create, _log = self._run(employees, cdo_dates, {(SHIFT, ROLE, FRI_18): 3})

		self.assertEqual(self._counts_raised(create), {f"EMP-{i}": 2 for i in range(4)})

	def test_other_roles_and_shifts_do_not_share_the_exclusion(self):
		# The post is matched on shift and role together
		employee = make_employee("EMP-1")
		create, _log = self._run(
			[employee],
			{"EMP-1": [SAT_12, SAT_19]},
			{("Other Shift", ROLE, SAT_12): 1, (SHIFT, "Other Role", SAT_19): 1},
		)

		self.assertEqual(self._counts_raised(create), {"EMP-1": 2})

	def test_employee_without_shift_or_role_is_counted_as_before(self):
		# AC6: every Client Day Off counts, even if some post is Client Post Off
		no_shift = make_employee("EMP-NOSHIFT", shift=None)
		no_role = make_employee("EMP-NOROLE", role=None)
		cdo_dates = {
			"EMP-NOSHIFT": [SAT_12, SAT_19],
			"EMP-NOROLE": [SAT_12, SAT_19],
		}
		create, _log = self._run(
			[no_shift, no_role],
			cdo_dates,
			{(SHIFT, ROLE, SAT_12): 1, (SHIFT, ROLE, SAT_19): 1},
		)

		self.assertEqual(self._counts_raised(create), {"EMP-NOSHIFT": 2, "EMP-NOROLE": 2})

	def test_error_on_one_employee_is_logged_and_the_rest_are_processed(self):
		# AC8
		employees = [make_employee("EMP-BAD"), make_employee("EMP-GOOD")]
		cdo_dates = {"EMP-BAD": [SUN_13, MON_14], "EMP-GOOD": [SUN_13, MON_14]}

		def fail_for_bad(employee, *args, **kwargs):
			if employee.name == "EMP-BAD":
				raise ValueError("boom")

		create, log_error = self._run(employees, cdo_dates, create_side_effect=fail_for_bad)

		self.assertEqual(create.call_count, 2)
		self.assertEqual(log_error.call_count, 1)
		kwargs = log_error.call_args.kwargs
		self.assertIn("EMP-BAD", kwargs["title"])
		self.assertIn("EMP-BAD", kwargs["message"])

	def test_post_off_counts_are_keyed_by_shift_role_and_date(self):
		rows = [
			frappe._dict(shift=SHIFT, operations_role=ROLE, date=SAT_12, post_count=3),
		]
		with patch(f"{MODULE}.frappe.get_all", return_value=rows) as get_all:
			result = get_client_post_off_counts(date(2026, 12, 6), date(2026, 12, 19))

		self.assertEqual(result, {(SHIFT, ROLE, SAT_12): 3})
		self.assertEqual(get_all.call_count, 1)
		self.assertEqual(get_all.call_args.kwargs["filters"]["post_status"], "Client Post Off")


class TestCreateOrUpdateRules(FrappeTestCase):
	"""AC7: Pending and Completed checkers repeat and increment exactly as before."""

	def _run(self, status, cdo_count, repeat_count=2):
		employee = make_employee("EMP-1", shift=None)
		existing = [{"name": "OPR-RCDOC-EMP-1-Week 50-51 2026", "status": status, "repeat_count": repeat_count}]
		with patch(f"{MODULE}.frappe.get_all", return_value=existing), patch(
			f"{MODULE}.frappe.db.get_value", return_value=None
		), patch(f"{MODULE}.frappe.delete_doc_if_exists") as delete, patch(
			f"{MODULE}._create_new_cdo_checker"
		) as create:
			create_or_update_cdo_checker(
				employee, date(2026, 12, 6), date(2026, 12, 19), cdo_count, date(2026, 12, 9)
			)
		return delete, create

	def test_pending_with_count_still_above_1_is_replaced_with_repeat_plus_1(self):
		delete, create = self._run("Pending", 2, repeat_count=2)

		delete.assert_called_once()
		self.assertEqual(create.call_args.kwargs["repeat_count"], 3)
		self.assertEqual(create.call_args.kwargs["cdo_count"], 2)
		self.assertEqual(create.call_args.kwargs["reporting_week"], "Week 50-51 2026")

	def test_pending_with_count_1_is_left_alone(self):
		delete, create = self._run("Pending", 1)

		delete.assert_not_called()
		create.assert_not_called()

	def test_completed_with_count_above_1_creates_new_checker_with_repeat_1(self):
		delete, create = self._run("Completed", 3, repeat_count=4)

		delete.assert_not_called()
		self.assertEqual(create.call_args.kwargs["repeat_count"], 1)
		self.assertEqual(create.call_args.kwargs["cdo_count"], 3)
