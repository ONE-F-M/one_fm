import inspect

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.employee_paid_holiday_timesheet.employee_paid_holiday_timesheet import (
    EmployeePaidHolidayTimesheet,
)
from one_fm.overrides import timesheet as timesheet_override
from one_fm.overrides.timesheet import TimesheetOveride

REMOVED_CONTROLLER_METHODS = (
    "validate_start_date",
    "before_save",
    "set_approver",
    "before_submit",
    "on_submit",
    "notify_the_employee",
    "on_cancel",
    "cancel_the_attendance",
    "create_attendance",
    "check_approver",
)
REMOVED_MODULE_FUNCTIONS = (
    "timesheet_automation",
    "days_of_month",
    "calculate_hourly_rate",
    "get_post",
    "get_contrat_item_detail",
    "set_billing_hours",
    "add_time_log",
    "validate_timesheet_count",
    "validate_date",
    "create_notification_log",
)


class TestTimesheetOverride(FrappeTestCase):
    def test_controller_has_no_lifecycle_methods(self):
        for name in REMOVED_CONTROLLER_METHODS:
            self.assertNotIn(name, TimesheetOveride.__dict__)

    def test_module_has_no_lifecycle_functions(self):
        for name in REMOVED_MODULE_FUNCTIONS:
            self.assertFalse(hasattr(timesheet_override, name), name)

    def test_validate_keeps_the_calculations_only(self):
        source = inspect.getsource(TimesheetOveride.validate)
        for call in ("set_status", "validate_dates", "validate_time_logs", "update_cost", "set_dates"):
            self.assertIn(f"self.{call}()", source)
        self.assertNotIn("set_approver", source)
        self.assertNotIn("validate_start_date", source)
        self.assertNotIn("calculate_hours", source)

    def test_fetch_approver_stays_whitelisted(self):
        self.assertIn(timesheet_override.fetch_approver, frappe.whitelisted)

    def test_paid_holiday_timesheet_no_longer_creates_or_cancels_timesheets(self):
        self.assertFalse(hasattr(EmployeePaidHolidayTimesheet, "create_timesheet_for_items"))
        self.assertFalse(hasattr(EmployeePaidHolidayTimesheet, "cancel_timesheets"))
        for method in (EmployeePaidHolidayTimesheet.on_submit, EmployeePaidHolidayTimesheet.on_cancel):
            source = inspect.getsource(method)
            self.assertNotIn("create_timesheet_for_items", source)
            self.assertNotIn("cancel_timesheets", source)
