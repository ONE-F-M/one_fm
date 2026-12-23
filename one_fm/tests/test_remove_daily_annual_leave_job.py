# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The nightly annual leave increase runs in Processa, so one_fm no longer schedules or defines it."""

from frappe.tests.utils import FrappeTestCase

from one_fm import hooks, utils

REMOVED_JOB = "one_fm.utils.increase_daily_leave_balance"
REMOVED_FUNCTIONS = (
	"increase_daily_leave_balance",
	"update_leave_ledger_for_paid_annual_leave",
	"get_new_leave_allocated_for_annual_paid_leave",
	"get_paid_annual_leave_allocation_list",
)


class TestRemoveDailyAnnualLeaveJob(FrappeTestCase):
	def test_daily_scheduler_has_no_annual_leave_job(self):
		self.assertNotIn(REMOVED_JOB, hooks.scheduler_events["daily"])

	def test_utils_no_longer_defines_the_job_or_its_helpers(self):
		for name in REMOVED_FUNCTIONS:
			self.assertFalse(hasattr(utils, name), f"one_fm.utils still defines {name}")
