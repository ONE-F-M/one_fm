# Copyright (c) 2024, ONE FM and contributors
# For license information, please see license.txt
import frappe
from frappe.model.document import Document
from frappe import _


class DefaultShiftChecker(Document):
	def on_submit(self):
		self.update_employee_shift_details()

	def before_submit(self):
		if self.status != "Completed":
			frappe.throw(_("Please ensure that the status is set to Completed"))

	def update_employee_shift_details(self):
		"""
			Updates the employee's shift or reliever status based on the action type.
		"""
		employee = frappe.get_doc("Employee", self.employee)

		if self.action_type == "Update Employee's Roster":
			return # No action needed for roster update

		field_updates = {
			"Shift Allocation Update": {
				"shift": self.new_shift_allocation,
				"custom_operations_role_allocation": self.new_operations_role_allocation
			},
			"Mark Employee as Day Off Reliever": {
				"custom_is_reliever": 1,
				"custom_is_weekend_reliever": 0
			},
			"Mark Employee as Weekend Reliever": {
				"custom_is_reliever": 0,
				"custom_is_weekend_reliever": 1
			},
			"UnMark Employee as Day Off Reliever": {
				"custom_is_reliever": 0
			},
			"UnMark Employee as Weekend Reliever": {
				"custom_is_weekend_reliever": 0
			},
		}

		if self.action_type in field_updates:
			employee.update(field_updates[self.action_type])
			employee.save()
