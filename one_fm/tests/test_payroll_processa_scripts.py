# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Trigger Monthly Payroll Run process runs, and the Python that calls them.

The scripts live on the site and move between sites with the process export, so their bodies
are mirrored in SCRIPTS. test_site_scripts_match_this_file catches a site copy that has drifted
from the reviewed one.

SCRIPTS is empty for now: the reviewed script bodies (corrected/WI-005131/) were not in the
repository when WI-005131 was built, and they are not invented here. Paste each reviewed body
under its Server Script name; the match test then guards it. The behaviour tests for the
scripts (period dates, site allowance, overtime, sick leave deduction, create payroll entry)
need those bodies and are still to be added.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides.payroll_entry import get_start_end_dates

SCRIPTS = {}

COMPUTE_SCRIPT = "Trigger Monthly Payroll Run - Compute Payroll Period Date"


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestGetStartEndDates(FrappeTestCase):
	"""get_start_end_dates is a thin caller of the Compute Payroll Period Date script."""

	def test_throws_naming_the_script_when_it_is_missing(self):
		with patch("one_fm.one_fm.processa_rules.site_rules", return_value=None) as site_rules:
			with self.assertRaises(frappe.ValidationError) as caught:
				get_start_end_dates("Monthly")
		site_rules.assert_called_once_with(COMPUTE_SCRIPT)
		self.assertIn(COMPUTE_SCRIPT, str(caught.exception))

	def test_monthly_returns_the_period_the_script_computes(self):
		period = {"start_date": "2026-10-24", "end_date": "2026-11-23"}
		with patch("one_fm.one_fm.processa_rules.site_rules", return_value={"payroll_period": lambda: period}) as site_rules:
			result = get_start_end_dates("Monthly")
		site_rules.assert_called_once_with(COMPUTE_SCRIPT)
		self.assertEqual(result.start_date, "2026-10-24")
		self.assertEqual(result.end_date, "2026-11-23")

	def test_other_frequencies_return_no_dates_and_do_not_call_the_rule(self):
		def fail():
			raise AssertionError("payroll_period must only run for Monthly")

		with patch("one_fm.one_fm.processa_rules.site_rules", return_value={"payroll_period": fail}):
			result = get_start_end_dates("Weekly")
		self.assertIsNone(result.start_date)
		self.assertIsNone(result.end_date)
