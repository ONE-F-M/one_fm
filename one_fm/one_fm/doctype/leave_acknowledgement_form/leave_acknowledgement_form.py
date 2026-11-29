# Copyright (c) 2025, ONE FM and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class LeaveAcknowledgementForm(Document):
	

	def on_submit(self):
		self.set_previous_records_inactive()

	
	def set_previous_records_inactive(self):
		query = """ 
				UPDATE `tabLeave Acknowledgement Form`
				SET is_active = 0
				WHERE employee = %s
				AND is_active = 1
				AND NOT name = %s 
				"""
		frappe.db.sql(query, (self.employee, self.name))

