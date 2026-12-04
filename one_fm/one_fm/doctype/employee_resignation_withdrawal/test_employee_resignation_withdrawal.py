# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import frappe
from contextlib import contextmanager
from unittest.mock import patch

from frappe.model.document import Document
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.employee_resignation_withdrawal.test_employee_resignation_withdrawal_processa_scripts import (
	CHECK_SUBMIT,
	ensure_server_script,
)


class TestEmployeeResignationWithdrawal(FrappeTestCase):
	def setUp(self):
		emp_name = _make_employee("test_erw_employee@example.com", "Test ERW Employee")
		self.employee = frappe.get_doc("Employee", emp_name)

		# The replacement-PMR rule is read from the process map's Server Script, so the site needs it.
		# Its approval is a deployment step of the process import, not what these tests cover.
		approval = patch("processa.processa_engine.engine._check_script_permissions")
		approval.start()
		self.addCleanup(approval.stop)
		ensure_server_script()

		# Create an Employee Resignation
		self.resignation = frappe.get_doc({
			"doctype": "Employee Resignation",
			"employee": self.employee.name,
			"resignation_initiation_date": frappe.utils.today(),
			"reason_for_exit": "Better opportunity",
			"resignation_letter": "/files/resignation_letter.txt",
			"status": "Pending",
			"relieving_date": frappe.utils.add_days(frappe.utils.today(), 30)
		}).insert()

	def tearDown(self):
		frappe.db.rollback()

	def test_a_save_without_the_check_submit_script_is_refused(self):
		frappe.delete_doc("Server Script", CHECK_SUBMIT, force=True)

		with self.assertRaises(frappe.ValidationError) as context:
			frappe.get_doc({
				"doctype": "Employee Resignation Withdrawal",
				"employee_resignation": self.resignation.name,
				"reason": "Changed my mind",
			}).insert()

		self.assertIn(
			"Server Script Resignation Withdrawal — Check Submit is missing. "
			"Import the Employee resignation withdrawal process configuration.",
			str(context.exception),
		)

	def test_a_completed_replacement_pmr_blocks_the_withdrawal(self):
		with patch(
			"one_fm.one_fm.processa_rules.site_rules",
			return_value={"blocking_pmr": lambda resignation: "PMR-0001"},
		):
			with self.assertRaises(frappe.ValidationError) as context:
				frappe.get_doc({
					"doctype": "Employee Resignation Withdrawal",
					"employee_resignation": self.resignation.name,
					"reason": "Changed my mind",
				}).insert()

		self.assertIn("Cannot withdraw resignation because the replacement Project Manpower Request (PMR-0001)", str(context.exception))

	def test_a_supervisor_cannot_raise_a_withdrawal_for_their_employee(self):
		# Supervisors hold "Employee", which the DocType grants create.
		frappe.db.set_value("Employee", self.employee.name, "user_id", _make_user("test_erw_employee@example.com"))
		erw = frappe.get_doc({
			"doctype": "Employee Resignation Withdrawal",
			"employee_resignation": self.resignation.name,
			"reason": "Raised by supervisor",
		})

		with self._acting_as("test_erw_supervisor@example.com"):
			with self.assertRaises(frappe.PermissionError):
				erw.insert()

		self.assertFalse(frappe.db.exists("Employee Resignation Withdrawal", {"employee_resignation": self.resignation.name}))

	def test_an_employee_can_raise_a_withdrawal_for_their_own_resignation(self):
		frappe.db.set_value("Employee", self.employee.name, "user_id", _make_user("test_erw_employee@example.com"))

		with self._acting_as("test_erw_employee@example.com"):
			erw = frappe.get_doc({
				"doctype": "Employee Resignation Withdrawal",
				"employee_resignation": self.resignation.name,
				"reason": "Changed my mind",
			}).insert()

		self.assertEqual(erw.employee, self.employee.name)

	def test_the_offboarding_officer_can_raise_a_withdrawal_on_an_employee_behalf(self):
		frappe.db.set_value("Employee", self.employee.name, "user_id", _make_user("test_erw_employee@example.com"))

		with self._acting_as("test_erw_offboarding@example.com", roles=("Employee", "Offboarding Officer")):
			erw = frappe.get_doc({
				"doctype": "Employee Resignation Withdrawal",
				"employee_resignation": self.resignation.name,
				"reason": "Employee asked HR to withdraw",
			}).insert()

		self.assertEqual(erw.employee, self.employee.name)

	def test_a_withdrawal_cannot_name_a_different_employee_than_its_resignation(self):
		# Naming yourself as employee on someone else's resignation must not pass the ownership check.
		other_employee = _make_employee("test_erw_other_employee@example.com", "Test ERW Other Employee")

		with self.assertRaises(frappe.ValidationError) as context:
			frappe.get_doc({
				"doctype": "Employee Resignation Withdrawal",
				"employee_resignation": self.resignation.name,
				"employee": other_employee,
				"reason": "Test",
			}).insert()

		self.assertTrue("is not the employee on resignation" in str(context.exception))

	@contextmanager
	def _acting_as(self, user, roles=("Employee",)):
		"""Run as a user holding only the given roles, with the DocType permission check stubbed out."""
		with patch.object(Document, "check_permission", return_value=None):
			with patch.object(frappe, "get_roles", return_value=list(roles)):
				original = frappe.session.user
				frappe.session.user = user
				try:
					yield
				finally:
					frappe.session.user = original

	def test_approvers_follow_the_employee_current_record(self):
		stale_user = _make_user("test_erw_stale_supervisor@example.com")
		frappe.db.set_value("Employee Resignation", self.resignation.name, {
			"supervisor": stale_user,
			"project_manager": stale_user,
		})

		new_supervisor = _make_employee_with_user("test_erw_new_supervisor@example.com", "Test ERW New Supervisor")
		new_pm = _make_employee_with_user("test_erw_new_pm@example.com", "Test ERW New PM")
		frappe.db.set_value("Employee", self.employee.name, "reports_to", new_supervisor)
		frappe.db.set_value("Project", self.employee.project, "project_manager", new_pm)

		erw = frappe.get_doc({
			"doctype": "Employee Resignation Withdrawal",
			"employee_resignation": self.resignation.name,
			"reason": "Changed my mind",
		}).insert()

		self.assertEqual(erw.supervisor, "test_erw_new_supervisor@example.com")
		self.assertEqual(erw.project_manager, "test_erw_new_pm@example.com")

	def test_approvers_fall_back_to_the_resignation_when_none_is_current(self):
		resignation_user = _make_user("test_erw_resignation_approver@example.com")
		frappe.db.set_value("Employee Resignation", self.resignation.name, {
			"supervisor": resignation_user,
			"project_manager": resignation_user,
		})
		frappe.db.set_value("Employee", self.employee.name, {"reports_to": None, "site": None})
		frappe.db.set_value("Project", self.employee.project, "project_manager", None)

		erw = frappe.get_doc({
			"doctype": "Employee Resignation Withdrawal",
			"employee_resignation": self.resignation.name,
			"reason": "Changed my mind",
		}).insert()

		self.assertEqual(erw.supervisor, resignation_user)
		self.assertEqual(erw.project_manager, resignation_user)

	def test_a_closed_withdrawal_keeps_the_approvers_who_acted_on_it(self):
		erw = frappe.get_doc({
			"doctype": "Employee Resignation Withdrawal",
			"employee_resignation": self.resignation.name,
			"reason": "Changed my mind",
			"resignation_withdrawal_letter": "/files/test.txt",
		}).insert()
		approver = _make_user("test_erw_old_supervisor@example.com")
		erw.db_set({"supervisor": approver, "workflow_state": "Rejected", "reason_for_rejection": "No"})
		new_supervisor = _make_employee_with_user("test_erw_moved_supervisor@example.com", "Test ERW Moved Supervisor")
		frappe.db.set_value("Employee", self.employee.name, "reports_to", new_supervisor)

		erw.reload()
		erw.save()

		self.assertEqual(erw.supervisor, approver)

	def test_withdraw_resignation_completes_the_submit_for_review_task(self):
		from one_fm.api.v1 import resignation as resignation_api

		task = {"instance_name": "instance-1", "task_id": "submit_for_review"}
		with patch.object(resignation_api, "ensure_own_employee"), patch.object(
			resignation_api, "get_waiting_task", side_effect=[task, None]
		) as waiting, patch.object(resignation_api, "complete_waiting_task") as complete:
			response = resignation_api.withdraw_resignation(
				employee_id=self.employee.name, reason="Changed my mind"
			)

		self.assertEqual(response["status"], "success")
		waiting.assert_called_with("Employee Resignation Withdrawal", response["name"], "Submit for Review")
		complete.assert_called_once_with(task, "Submit for Review")

	def test_withdraw_resignation_refuses_when_the_task_cannot_be_found(self):
		from one_fm.api.v1 import resignation as resignation_api

		with patch.object(resignation_api, "ensure_own_employee"), patch.object(
			resignation_api, "get_waiting_task", return_value=None
		), patch.object(resignation_api, "complete_waiting_task") as complete:
			with self.assertRaises(frappe.ValidationError) as context:
				resignation_api.withdraw_resignation(employee_id=self.employee.name, reason="Changed my mind")

		self.assertIn("could not be submitted for review", str(context.exception))
		complete.assert_not_called()

	def test_withdraw_resignation_shows_the_gate_message_when_the_task_comes_back(self):
		from one_fm.api.v1 import resignation as resignation_api

		task = {"instance_name": "instance-1", "task_id": "submit_for_review"}

		def gate_sends_it_back(task, action):
			name = frappe.db.get_value("Employee Resignation Withdrawal", {"employee": self.employee.name})
			frappe.get_doc("Employee Resignation Withdrawal", name).add_comment(
				"Comment", "This withdrawal needs fixing before it can move on:<br>- Select the Employee Resignation to withdraw."
			)

		with patch.object(resignation_api, "ensure_own_employee"), patch.object(
			resignation_api, "get_waiting_task", return_value=task
		), patch.object(resignation_api, "complete_waiting_task", side_effect=gate_sends_it_back):
			with self.assertRaises(frappe.ValidationError) as context:
				resignation_api.withdraw_resignation(employee_id=self.employee.name, reason="Changed my mind")

		self.assertIn("Select the Employee Resignation to withdraw.", str(context.exception))


def _make_user(email):
	if not frappe.db.exists("User", email):
		frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}).insert()
	return email


def _make_employee_with_user(email, employee_name):
	emp_name = _make_employee(email, employee_name)
	frappe.db.set_value("Employee", emp_name, "user_id", _make_user(email))
	return emp_name


def _make_employee(employee_id, employee_name):
	company = frappe.db.get_single_value("Global Defaults", "default_company") or frappe.get_all("Company", limit=1)[0].name
	existing = frappe.db.get_value("Employee", {"employee": employee_id})
	if not existing:
		doc = frappe.get_doc({
			"doctype": "Employee",
			"employee": employee_id,
			"employee_name": employee_name,
			"first_name": employee_name,
			"last_name": "Test",
			"one_fm_first_name_in_arabic": "تست",
			"one_fm_last_name_in_arabic": "تست",
			"gender": "Male",
			"date_of_birth": "1990-01-01",
			"company": company,
			"department": _get_or_create_department("Test Department", company),
			"one_fm_basic_salary": 1000,
			"date_of_joining": frappe.utils.add_days(frappe.utils.today(), -100),
			"status": "Active",
			"project": _get_or_create_project("Test ERW Project", company),
			"designation": _get_or_create_designation("Test ERW Designation")
		}).insert()
		return doc.name
	return existing

def _get_or_create_project(project_name, company):
	if not frappe.db.exists("Project", project_name):
		frappe.get_doc({
			"doctype": "Project",
			"project_name": project_name,
			"company": company
		}).insert()
	return project_name

def _get_or_create_designation(designation_name):
	if not frappe.db.exists("Designation", designation_name):
		frappe.get_doc({
			"doctype": "Designation",
			"designation_name": designation_name
		}).insert()
	return designation_name

def _get_or_create_department(department_name, company):
	# The actual name in DB is usually 'Department Name - Company Abbr'
	# To make it simple, let's just create a unique one or get it if exists
	company_abbr = frappe.get_cached_value('Company', company, 'abbr') or company
	full_dept_name = f"{department_name} - {company_abbr}"

	if not frappe.db.exists("Department", full_dept_name):
		frappe.get_doc({
			"doctype": "Department",
			"department_name": department_name,
			"department_code": "TEST-DEPT",
			"company": company
		}).insert()
	return full_dept_name
