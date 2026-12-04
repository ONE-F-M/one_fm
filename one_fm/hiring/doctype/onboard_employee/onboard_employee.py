# -*- coding: utf-8 -*-
# Copyright (c) 2021, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.model.document import Document

class OnboardEmployee(Document):
	def validate(self):
		# The Employee is written by the map script Create Onboarding Record and never exists at insert.
		# Frappe pre-fills every Employee Link field of a new document with the creator's
		# own Employee when that user holds exactly one Employee User Permission
		# (frappe/permissions.py: filter_allowed_docs_for_doctype), which would silently
		# point the whole onboarding at the onboarding officer.
		if self.is_new():
			self.employee = None

		# update employee arabic name
		self.employee_name_in_arabic = " ".join(filter(None, [self.first_name_in_arabic, self.second_name_in_arabic, self.third_name_in_arabic, self.fourth_name_in_arabic, self.last_name_in_arabic]))
		
		if not self.number_of_days_off:
			frappe.throw(_("Please set the number of days off."))
		if self.day_off_category == "Weekly":
			if frappe.utils.cint(self.number_of_days_off) > 7:
				frappe.throw(_("Number of days off cannot be more than a week."))
		elif self.day_off_category == "Monthly":
			if frappe.utils.cint(self.number_of_days_off) > 30:
				frappe.throw(_("Number of days off cannot be more than a month."))
		self.validate_attendance_by_timesheet()

	def validate_attendance_by_timesheet(self):
		if self.attendance_by_timesheet:
			self.shift_working = False
			self.operations_shift = ''
			self.default_shift = ''
			self.operation_site = ''

	def on_update_after_submit(self):
		self.validate_name_change()
	
 
	def validate_name_change(self):
		"""Update the Employee record from an onboard employee record when any of the arabic names are changed"""
		if self.employee:
			change_dict = {}
			employee_doc = frappe.get_doc("Employee",self.employee)
			old_doc = self.get_doc_before_save()
			if old_doc.first_name_in_arabic != self.first_name_in_arabic:
				change_dict['one_fm_first_name_in_arabic'] = self.first_name_in_arabic
			if old_doc.second_name_in_arabic != self.second_name_in_arabic:
				change_dict['one_fm_second_name_in_arabic'] = self.second_name_in_arabic
			if old_doc.third_name_in_arabic != self.third_name_in_arabic:
				change_dict['one_fm_third_name_in_arabic'] = self.third_name_in_arabic
			if old_doc.fourth_name_in_arabic != self.fourth_name_in_arabic:
				change_dict['one_fm_fourth_name_in_arabic'] = self.fourth_name_in_arabic
			if old_doc.last_name_in_arabic != self.last_name_in_arabic:
				change_dict['one_fm_last_name_in_arabic'] = self.last_name_in_arabic
			if change_dict:
				employee_doc.update(change_dict)
				employee_doc.save()
				frappe.db.commit()
			
# Visa Request details the map script Create Onboarding Record copies onto the new Employee.
# PAM Designation has its own fallback chain (Job Applicant, ERF) in that script.
# visa_date_of_expiry lands on one_fm_date_of_issuance_of_visa, labelled "Date of Visa Expiry".
VISA_AND_PAM_FIELDS = {
	"pam_file": "pam_file",
	"work_permit_salary": "work_permit_salary",
	"visa_centralized_number": "one_fm_centralized_number",
	"visa_reference_number": "one_fm_visa_reference_number",
	"visa_date_of_expiry": "one_fm_date_of_issuance_of_visa",
}


def set_visa_and_pam_details(onboarding, employee):
	"""Carry the Visa Request details off the onboarding onto the Employee."""
	for source, target in VISA_AND_PAM_FIELDS.items():
		value = onboarding.get(source)
		# An onboarding with no Visa Request linked fetches nothing, and must not blank a
		# value the Employee already carries from somewhere else.
		if value:
			employee.set(target, value)

