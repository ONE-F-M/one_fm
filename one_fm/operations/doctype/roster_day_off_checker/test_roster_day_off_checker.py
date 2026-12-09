# Copyright (c) 2022, ONE FM and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate

from one_fm.operations.doctype.roster_day_off_checker.roster_day_off_checker import (
	CHECKER_PROCESS,
	calculate_expected_days_off,
	generate_checker,
	is_exit_before_month_midpoint,
	start_checker_process,
)

MODULE = "one_fm.operations.doctype.roster_day_off_checker.roster_day_off_checker"


class TestRosterDayOffChecker(FrappeTestCase):
	def test_standard_month_before_midpoint_forces_zero(self):
		# Final working date before the 15th of a standard month -> expected days off 0
		relieving_date = getdate("2026-07-10")
		self.assertTrue(is_exit_before_month_midpoint(relieving_date, relieving_date))

	def test_standard_month_day_before_cutoff_forces_zero(self):
		# The 14th is still before the 15th cutoff for standard months
		relieving_date = getdate("2026-07-14")
		self.assertTrue(is_exit_before_month_midpoint(relieving_date, relieving_date))

	def test_standard_month_on_cutoff_uses_existing_calculation(self):
		# The 15th is the cutoff (inclusive) -> existing proportional calculation applies
		relieving_date = getdate("2026-07-15")
		self.assertFalse(is_exit_before_month_midpoint(relieving_date, relieving_date))

	def test_standard_month_after_cutoff_uses_existing_calculation(self):
		relieving_date = getdate("2026-07-20")
		self.assertFalse(is_exit_before_month_midpoint(relieving_date, relieving_date))

	def test_february_before_midpoint_forces_zero(self):
		# February final working date before the 14th -> expected days off 0
		relieving_date = getdate("2026-02-13")
		self.assertTrue(is_exit_before_month_midpoint(relieving_date, relieving_date))

	def test_february_on_cutoff_uses_existing_calculation(self):
		# The 14th is the February cutoff (inclusive) -> existing calculation applies
		relieving_date = getdate("2026-02-14")
		self.assertFalse(is_exit_before_month_midpoint(relieving_date, relieving_date))

	def test_february_after_cutoff_uses_existing_calculation(self):
		relieving_date = getdate("2026-02-20")
		self.assertFalse(is_exit_before_month_midpoint(relieving_date, relieving_date))

	def test_leap_year_february_uses_fourteenth_cutoff(self):
		# February always uses the 14th cutoff, including leap years (2024 has 29 days)
		self.assertTrue(is_exit_before_month_midpoint(getdate("2024-02-13"), getdate("2024-02-13")))
		self.assertFalse(is_exit_before_month_midpoint(getdate("2024-02-14"), getdate("2024-02-14")))

	def test_no_relieving_date_uses_existing_calculation(self):
		# Non-exiting employee (no relieving date) -> rule never applies
		self.assertFalse(is_exit_before_month_midpoint(getdate("2026-07-10"), None))

	def test_period_end_not_clamped_to_exit_uses_existing_calculation(self):
		# When the period end is not the employee's final working day (e.g. exit falls in a
		# later month, so the period end is the month-end), the rule must not fire even
		# though the relieving day is before a midpoint.
		period_end = getdate("2026-07-31")
		relieving_date = getdate("2026-08-10")
		self.assertFalse(is_exit_before_month_midpoint(period_end, relieving_date))

	def test_accepts_string_dates(self):
		# Values may arrive as strings from SQL/UI; the helper normalises via getdate
		self.assertTrue(is_exit_before_month_midpoint("2026-07-10", "2026-07-10"))
		self.assertFalse(is_exit_before_month_midpoint("2026-07-31", "2026-08-10"))


class TestCalculateExpectedDaysOff(FrappeTestCase):
	def test_fully_suspended_month_forces_zero(self):
		# AC1: employee suspended every day of a 30-day month -> 0 applicable days -> 0 days off
		self.assertEqual(calculate_expected_days_off(0, 30, 4), 0)

	def test_fully_suspended_week_forces_zero(self):
		# AC1: employee suspended every day of the week -> 0 applicable days -> 0 days off
		self.assertEqual(calculate_expected_days_off(0, 7, 1), 0)

	def test_monthly_no_deductions_returns_full_entitlement(self):
		# No suspended/leave days -> applicable days == days in month -> full entitlement
		self.assertEqual(calculate_expected_days_off(30, 30, 4), 4)

	def test_monthly_partial_suspension_subtracts_days(self):
		# AC2/AC3 Monthly: 30-day month, 4 days off/month, 15 suspended days.
		# Applicable = 30 - 15 = 15 -> 15 / 30 * 4 = 2
		self.assertEqual(calculate_expected_days_off(15, 30, 4), 2)

	def test_weekly_no_deductions_returns_full_entitlement(self):
		# 7-day week, 1 day off/week, no deductions -> full entitlement
		self.assertEqual(calculate_expected_days_off(7, 7, 1), 1)

	def test_weekly_partial_suspension_subtracts_days(self):
		# AC2/AC3 Weekly: 7-day week, 2 days off/week, 3 suspended days.
		# Applicable = 7 - 3 = 4 -> 4 / 7 * 2
		self.assertAlmostEqual(calculate_expected_days_off(4, 7, 2), 4 / 7 * 2)

	def test_zero_total_days_returns_zero(self):
		# Guard against division by zero when the comparison period collapses to nothing
		self.assertEqual(calculate_expected_days_off(0, 0, 4), 0)

	def test_rounding_behaviour_matches_caller(self):
		# The caller rounds the result; here we confirm the raw proportional value so the
		# rounding contract (round() applied in add_period) stays explicit.
		# 20 applicable / 30 days * 4 = 2.666...
		self.assertAlmostEqual(calculate_expected_days_off(20, 30, 4), 20 / 30 * 4)
		self.assertEqual(round(calculate_expected_days_off(20, 30, 4)), 3)


class TestGenerateChecker(FrappeTestCase):
	"""The list view button starts the Processa map instead of running the old scheduled job."""

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_enqueues_the_start_with_the_active_model(self):
		with patch(f"{MODULE}.frappe.only_for"):
			with patch(f"{MODULE}.frappe.db.get_value", return_value="Model A") as get_value:
				with patch(f"{MODULE}.frappe.enqueue") as enqueue:
					generate_checker()

		get_value.assert_called_once_with(
			"BPMN Process Model", {"process_name": CHECKER_PROCESS, "is_active": 1}
		)
		enqueue.assert_called_once_with(
			start_checker_process, queue="long", timeout=4000, model_name="Model A"
		)

	def test_throws_when_the_process_is_not_active(self):
		with patch(f"{MODULE}.frappe.only_for"):
			with patch(f"{MODULE}.frappe.db.get_value", return_value=None):
				with patch(f"{MODULE}.frappe.enqueue") as enqueue:
					with self.assertRaises(frappe.ValidationError):
						generate_checker()

		enqueue.assert_not_called()

	def test_user_without_system_manager_is_refused(self):
		frappe.set_user("Guest")
		# frappe.only_for returns early while frappe.flags.in_test is set.
		in_test = frappe.flags.in_test
		frappe.flags.in_test = False
		try:
			with patch(f"{MODULE}.frappe.enqueue") as enqueue:
				with self.assertRaises(frappe.PermissionError):
					generate_checker()
		finally:
			frappe.flags.in_test = in_test

		enqueue.assert_not_called()
