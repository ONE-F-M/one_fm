# Copyright (c) 2023, ONE FM and contributors
# For license information, please see license.txt
import frappe
from frappe.model.document import Document


class MissingCheckin(Document):
	def validate(self):
		self.validate_date_and_shift()

	def validate_date_and_shift(self):
		if frappe.db.exists("Missing Checkin", {"date": self.date, "operations_shift": self.operations_shift}):
			frappe.throw("A record for this date and this shift already exists")
