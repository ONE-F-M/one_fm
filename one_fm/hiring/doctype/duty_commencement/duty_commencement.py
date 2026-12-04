# -*- coding: utf-8 -*-
# Copyright (c) 2021, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from one_fm.hiring.utils import update_onboarding_doc
from frappe.utils import today, getdate, cstr
from frappe import _


class DutyCommencement(Document):
	
	
	def translate_fields(self):
		#Translate the required fields into arabic
		try:
			emp_name_in_ar = frappe.db.get_value("Onboard Employee",self.onboard_employee,'employee_name_in_arabic') or ""
			nationality_arr = frappe.db.get_value("Nationality",self.nationality,'nationality_arabic') or ""
			position_arr = frappe.db.get_value("Designation",self.designation,'designation_in_arabic') or ""
			project_arr =  frappe.db.get_value("Project",self.project,'project_name_in_arabic') or ""
			self.name_in_arabic = emp_name_in_ar
			self.nationality_in_arabic = nationality_arr
			self.project_in_arabic = project_arr
			self.position_in_arabic = position_arr
		except: 
			frappe.log_error(title="Error Translating Duty Commencement fields", message=frappe.get_traceback())
			frappe.msgprint("Error Occured while translating page",alert=1)
	
	
	def sync_employee_from_onboarding(self):
		"""The Employee here only ever mirrors the Onboard Employee - it is written by
		OnboardEmployee.create_employee() once the real Employee record exists.

		Frappe pre-fills every Employee Link field of a new document with the creator's
		own Employee when that user holds exactly one Employee User Permission
		(frappe/permissions.py: filter_allowed_docs_for_doctype). On this read-only
		field, with fetch_if_empty set, that wrong value would never be corrected - the
		Duty Commencement would show the onboarding applicant's name while linking to
		the onboarding officer. Keep the link in step with the onboarding instead.
		"""
		if self.onboard_employee:
			self.employee = frappe.db.get_value("Onboard Employee", self.onboard_employee, "employee")

	def validate(self):
		self.sync_employee_from_onboarding()
		self.translate_fields()
		if not self.posting_date:
			self.posting_date = today()

		if getdate(self.date_of_joining) < getdate(self.posting_date):
			frappe.msgprint(_("Date of joining is before duty commencement posting date"), alert=True)

		self.set_progress()
		self.update_salary_details_from_job_offer()

	def update_salary_details_from_job_offer(self):
		if not self.salary_details and self.job_offer:
			job_offer = frappe.get_doc('Job Offer', self.job_offer)
			if job_offer.one_fm_salary_details:
				total_salary = 0
				for salary in job_offer.one_fm_salary_details:
					sd = self.append('salary_details')
					sd.salary_component = salary.salary_component
					sd.amount = salary.amount
					if "Basic" in salary.salary_component:
						self.basic_salary = salary.amount
					elif "Transportation" in salary.salary_component:
						self.transportation_salary = salary.amount
					elif "Accommodation" in salary.salary_component:
						self.accommodation_salary = salary.amount
					else:
						self.other_allowances_salary = salary.amount
					total_salary += salary.amount
				self.total_salary = total_salary

	def set_progress(self):
		progress_wf_list = {'Open': 0, 'Submitted for Applicant Review': 20, 'Applicant Signed and Uploaded': 100,
			'Applicant Not Signed': 40, 'Cancelled': 0}
		if self.workflow_state in progress_wf_list:
			self.progress = progress_wf_list[self.workflow_state]

	def on_trash(self):
		if self.docstatus == 0:
			update_onboarding_doc(self, True)
