# Copyright (c) 2023, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from frappe.utils import getdate
from one_fm.utils import get_approver

class EmployeeCheckinIssue(Document):
	pass

@frappe.whitelist()
def fetch_approver(employee, date=None):
	if employee:
		shift_detail = {"assigned_shift":'',"shift_supervisor":'', "shift":'',"shift_type":''}
		filters={"employee":employee}
		if date:
			filters["start_date"] = getdate(date)
		employee_shift = frappe.get_list(
			"Shift Assignment",
			fields=["name", "shift", "shift_type"],
			filters=filters,
			order_by='creation desc',
			limit_page_length=1
		)

		if employee_shift and len(employee_shift) > 0:
			approver = get_approver(employee)
			shift_detail['assigned_shift'] = employee_shift[0].name
			shift_detail['shift_supervisor'] = approver
			shift_detail['shift'] = employee_shift[0].shift
			shift_detail['shift_type'] = employee_shift[0].shift_type
			return shift_detail
		tail_end = ""
		if date:
			tail_end = "on {0}".format(date)
		frappe.throw("No shift assignment found for {employee} {tail_end}".format(employee=employee, tail_end=tail_end))
