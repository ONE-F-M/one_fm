# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from one_fm.one_fm import processa_rules

CLOSED_STATES = ("Approved", "Rejected")
# Roles that may raise a withdrawal for another employee; everyone else only for their own.
ON_BEHALF_ROLES = ("Offboarding Officer", "HR Manager", "System Manager")
CHECK_SUBMIT_SCRIPT = "Resignation Withdrawal — Check Submit"


class EmployeeResignationWithdrawal(Document):
	def validate(self):
		self.validate_requester()
		if self.workflow_state not in CLOSED_STATES:
			self.set_approver()
		self.validate_no_active_withdrawal()
		if self.employee_resignation:
			# The replacement-PMR rule lives in the process map's Server Script
			rules = processa_rules.site_rules(CHECK_SUBMIT_SCRIPT)
			if rules is None:
				frappe.throw(_("Server Script Resignation Withdrawal — Check Submit is missing. Import the Employee resignation withdrawal process configuration."))
			pmr_name = rules["blocking_pmr"](self.employee_resignation)
			if pmr_name:
				frappe.throw(_("Cannot withdraw resignation because the replacement Project Manpower Request ({0}) has already been completed or fulfilled. A replacement has likely already been hired. Please contact HR.").format(pmr_name))

		# Skip on the initial insert and while still a Draft: the mobile API (and
		# the desk "New" flow) creates the document first, then attaches the
		# letter via a direct db.set_value once the doc has a name --
		# resignation_withdrawal_letter is genuinely empty at that moment, and a
		# Draft may be saved incomplete before the requester submits it for
		# review. Enforced from "Submit for Review" onward.
		if (
			not self.is_new()
			and self.workflow_state not in (None, "", "Draft")
			and (not self.reason or not self.resignation_withdrawal_letter)
		):
			frappe.throw(_("You must provide both a Reason and a Withdrawal Letter to submit a withdrawal."), title=_("Missing Information"))


	def validate_requester(self):
		# Re-checked on any save that changes these fields: they are read-only on the form only.
		if not (self.has_value_changed("employee_resignation") or self.has_value_changed("employee")):
			return

		employee = self.employee
		if self.employee_resignation:
			resignation_employee = frappe.db.get_value("Employee Resignation", self.employee_resignation, "employee")
			# Approval acts on both fields, so they must name the same employee.
			if employee and employee != resignation_employee:
				frappe.throw(
					_("Employee {0} is not the employee on resignation {1}.").format(employee, self.employee_resignation),
					title=_("Employee Mismatch"),
				)
			employee = resignation_employee

		if not employee or set(ON_BEHALF_ROLES) & set(frappe.get_roles()):
			return

		if frappe.db.get_value("Employee", employee, "user_id") != frappe.session.user:
			frappe.throw(
				_("You can only withdraw your own resignation. Ask HR or the Offboarding Officer to raise a withdrawal for another employee."),
				frappe.PermissionError,
				title=_("Not Your Resignation"),
			)

	def validate_no_active_withdrawal(self):
		# One withdrawal request per employee at a time -- otherwise a second
		# request could get approved/rejected independently of the first and
		# leave the employee's resignation in an inconsistent state.
		if not self.employee:
			return

		existing = frappe.db.get_value(
			"Employee Resignation Withdrawal",
			{
				"employee": self.employee,
				"workflow_state": ["not in", ["Approved", "Rejected"]],
				"name": ["!=", self.name or ""],
			},
			"name",
		)
		if existing:
			frappe.throw(
				_("Withdrawal request {0} for this employee is still in progress. Please wait until it is Approved or Rejected before submitting another.").format(existing),
				title=_("Withdrawal Already In Progress"),
			)

	def set_approver(self):
		if not self.employee and self.employee_resignation:
			self.employee = frappe.db.get_value("Employee Resignation", self.employee_resignation, "employee")

		if not self.employee:
			return

		from one_fm.utils import get_approver_user, get_project_manager_user

		# Routing comes from the resignation; supervisor and project manager come from the employee's current record
		resignation = frappe._dict()
		if self.employee_resignation:
			resignation = frappe.db.get_value(
				"Employee Resignation", self.employee_resignation,
				["shift_working", "t4_admin", "cleaning_head_supervisor", "security_manager",
				 "supervisor", "project_manager"],
				as_dict=True,
			) or frappe._dict()
			if resignation:
				self.is_corporate = 0 if resignation.shift_working else 1
				self.t4_admin = resignation.t4_admin
				self.cleaning_head_supervisor = resignation.cleaning_head_supervisor
				self.security_manager = resignation.security_manager

		self.supervisor = get_approver_user(self.employee, skip_shift_supervisor=True) or resignation.supervisor
		self.project_manager = get_project_manager_user(self.employee) or resignation.project_manager

		# Set Offboarding Officer — first user with that role
		if not self.get("offboarding_officer"):
			from frappe.utils.user import get_users_with_role
			om_users = get_users_with_role("Offboarding Officer")
			if om_users:
				self.offboarding_officer = om_users[0]

