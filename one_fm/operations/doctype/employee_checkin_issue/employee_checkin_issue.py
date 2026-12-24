# Copyright (c) 2023, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from frappe.utils import getdate
from one_fm.api.notification import get_employee_user_id
from hrms.hr.doctype.shift_assignment.shift_assignment import get_shift_details
from one_fm.api.v1.utils import response
from one_fm.utils import (
	workflow_approve_reject, send_workflow_action_email, get_approver
)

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

@frappe.whitelist()
def create_checkin_issue(employee, issue_type, log_type, latitude, longitude, reason):
	try:
		shift_detail = fetch_approver(employee)
		checkin_issue_doc = frappe.new_doc("Employee Checkin Issue")
		checkin_issue_doc.employee = employee
		checkin_issue_doc.date = getdate()
		checkin_issue_doc.issue_type = issue_type
		checkin_issue_doc.log_type = log_type
		checkin_issue_doc.longitude = longitude
		checkin_issue_doc.latitude = latitude
		checkin_issue_doc.assigned_shift = shift_detail['assigned_shift']
		checkin_issue_doc.shift_supervisor = shift_detail['shift_supervisor']
		checkin_issue_doc.shift = shift_detail['shift']
		checkin_issue_doc.shift_type = shift_detail['shift_type']
		if reason:
			checkin_issue_doc.issue_details = reason
		checkin_issue_doc.save(ignore_permissions=True)
		frappe.db.commit()
		response("Success", 200, checkin_issue_doc.as_dict())
	except:
		frappe.log_error(message=frappe.get_traceback(), title='Employee Checkin Issue')
		response("Bad Request", 400, None, "Employee Checkin Issue")
