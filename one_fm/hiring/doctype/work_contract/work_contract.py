# -*- coding: utf-8 -*-
# Copyright (c) 2021, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from one_fm.hiring.utils import update_onboarding_doc
from frappe.utils import today
from frappe import _


class WorkContract(Document):
	def validate(self):
		if self.type == 'New Contract' and not self.onboard_employee:
			frappe.throw(_("New Contract Can be Created with Onboarding Reference Only"))
		if self.type == 'Amend Contract' and not self.employee:
			frappe.throw(_("New Contract Can be Created with Employee Reference Only"))
		if not self.posting_date:
			self.posting_date = today()
		self.set_progress()

	def set_progress(self):
		progress_wf_list = {'Open': 0, 'Submitted for Applicant Review': 10, 'Applicant Signed': 20,
			'Applicant not Signed': 100, 'Submitted to Legal': 40, 'Send to Authorised Signatory': 70, 'Completed': 100,
			'Cancelled': 0}
		if self.workflow_state in progress_wf_list:
			self.progress = progress_wf_list[self.workflow_state]

	def on_trash(self):
		if self.docstatus == 0:
			update_onboarding_doc(self, True)

	@frappe.whitelist()
	def get_authorized_signatory(self):
		authorize_signatory = []
		if self.pam_file_number:
			pam_authorized_signatory = frappe.get_doc("PAM Authorized Signatory List",{'pam_file_number':self.pam_file_number},["*"],as_dict = True)
			pam_auth_sign = pam_authorized_signatory.as_dict()
			for auth_sign in pam_auth_sign["authorized_signatory"]:
				authorize_signatory.append(auth_sign["authorized_signatory_name_english"])
		else:
			if self.erf:
				for_remote_working = frappe.db.get_value("ERF", self.erf, "for_remote_working")
				if not for_remote_working:
					frappe.msgprint(_("Please select a PAM File in ERF({0}) to get Authorised Signatory").format(self.erf))
		return authorize_signatory

	@frappe.whitelist()
	def fetch_authorised_signatory_details(self):
		if not self.select_authorised_signatory_signed_work_contract:
			frappe.throw(_("Please select Authorized Signatory!"))
		elif not self.pam_file_number:
			frappe.msgprint(_("Please select a PAM File in ERF({0}) to set PAM File Number in Work Contract").format(self.erf))
		else:
			pam_authorized_signatory = frappe.get_doc("PAM Authorized Signatory List",{'pam_file_number':self.pam_file_number},["authorized_signatory"],as_dict = True)
			pam_auth_sign = pam_authorized_signatory.as_dict()
			for auth_sign in pam_auth_sign["authorized_signatory"]:
				if self.select_authorised_signatory_signed_work_contract == auth_sign["authorized_signatory_name_english"]:
					civil_id = auth_sign["civil_id_number"]
					arabic_name = auth_sign["authorized_signatory_name_arabic"]
			return civil_id, arabic_name

@frappe.whitelist()
def get_employee_details_for_wc(type, employee=False, onboard_employee=False):
	if type == 'New Contract':
		if  not onboard_employee:
			return None
		else:
			return employee_details_for_wc(frappe.get_doc('Onboard Employee', onboard_employee))
	if type == 'Amend Contract':
		if not employee:
			return None
		else:
			return employee_details_for_wc(frappe.get_doc('Employee', employee))


def employee_details_for_wc(employee_or_oe):
	details = {}
	working_hours = 8
	details['employee_name'] = employee_or_oe.employee_name
	details['employee_name_in_arabic'] = employee_or_oe.employee_name_in_arabic
	details['passport_number'] = employee_or_oe.passport_number
	details['designation'] = employee_or_oe.designation
	details['effective_from'] = today()
	if employee_or_oe.doctype == 'Employee':
		details['nationality'] = employee_or_oe.one_fm_nationality
		details['civil_id'] = employee_or_oe.one_fm_civil_id
		details['monthly_salary'] = employee_or_oe.one_fm_basic_salary or employee_or_oe.work_permit_salary
		if employee_or_oe.one_fm_erf:
			working_hours = frappe.db.get_value('ERF', employee_or_oe.one_fm_erf, 'shift_hours')
	elif employee_or_oe.doctype == 'Onboard Employee':
		details['nationality'] = employee_or_oe.nationality
		details['civil_id'] = employee_or_oe.civil_id
		details['monthly_salary'] = employee_or_oe.job_offer_total_salary
		if employee_or_oe.erf:
			working_hours = frappe.db.get_value('ERF', employee_or_oe.erf, 'shift_hours')
		if employee_or_oe.job_offer:
			estimated_date_of_joining = frappe.db.get_value('Job Offer', employee_or_oe.job_offer, 'estimated_date_of_joining')
			if estimated_date_of_joining:
				details['effective_from'] = estimated_date_of_joining
	details['working_hours'] = working_hours
	return details
