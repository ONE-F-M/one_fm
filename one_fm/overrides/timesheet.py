import frappe
from hrms.overrides.employee_timesheet import *
from one_fm.utils import get_approver_user


class TimesheetOveride(Timesheet):
    def validate(self):
        self.set_status()
        self.validate_dates()
        self.validate_time_logs()
        self.update_cost()
        self.calculate_total_amounts()
        self.calculate_percentage_billed()
        self.set_dates()

@frappe.whitelist()
def fetch_approver(employee):
    if employee:
        approver_user = get_approver_user(employee)
        if approver_user:
            return approver_user

    frappe.throw("No approver found for {employee}".format(employee=employee))
