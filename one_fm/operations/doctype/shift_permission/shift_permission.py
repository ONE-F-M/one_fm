# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt
import frappe
from frappe.model.document import Document
from frappe.utils import getdate

from one_fm.utils import get_approver


class ShiftPermission(Document):
	def validate(self):
		if not self.title:
			self.title = self.emp_name


@frappe.whitelist()
def fetch_approver(employee, date=None):
	if employee:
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
			return {
				'shift_assignment':employee_shift[0].name,
				'approver':approver,
				'shift':employee_shift[0].shift,
				'shift_type':employee_shift[0].shift_type
			}

	frappe.throw("No shift assigned to {employee}".format(employee=employee))
