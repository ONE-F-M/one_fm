from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.api.v1.authentication import update_own_password
from one_fm.utils import get_approver

NEW_PASSWORD = frappe.generate_hash(length=12) + "Aa1!"


def _make_user():
	email = f"test-reviewer-{frappe.generate_hash(length=6)}@example.com"
	frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "Reviewer",
			"send_welcome_email": 0,
		}
	).insert(ignore_permissions=True)
	return email


def _make_employee(user, is_store_reviewer=0, reports_to=None):
	name = f"TEST-REVIEWER-{frappe.generate_hash(length=6)}"
	now = frappe.utils.now()
	company = frappe.db.get_value("Company", {}, "name")
	frappe.qb.into("Employee").columns(
		"name",
		"creation",
		"modified",
		"modified_by",
		"owner",
		"docstatus",
		"employee_name",
		"first_name",
		"status",
		"company",
	).insert(
		name,
		now,
		now,
		"Administrator",
		"Administrator",
		0,
		"Store Reviewer",
		"Store",
		"Active",
		company,
	).run()
	frappe.db.set_value(
		"Employee",
		name,
		{"user_id": user, "is_store_reviewer": is_store_reviewer, "reports_to": reports_to},
	)
	return name


class TestStoreReviewerApprover(FrappeTestCase):
	def setUp(self):
		self.manager_user = _make_user()
		self.manager = _make_employee(self.manager_user)
		self.reviewer_user = _make_user()
		self.other_user = _make_user()

	def tearDown(self):
		frappe.set_user("Administrator")

	def _flagged(self):
		return _make_employee(self.reviewer_user, 1, self.manager)

	def _unflagged(self):
		return _make_employee(self.other_user, 0, self.manager)

	def _resignation(self, employee):
		doc = frappe.new_doc("Employee Resignation")
		doc.employee = employee
		doc.supervisor = self.manager_user
		doc.project_manager = self.manager_user
		return doc

	def test_flagged_employee_is_their_own_approver(self):
		employee = self._flagged()

		self.assertEqual(get_approver(employee), employee)

	def test_unflagged_employee_keeps_reports_to_as_approver(self):
		employee = self._unflagged()

		self.assertEqual(get_approver(employee), self.manager)

	def test_resignation_of_flagged_employee_uses_the_reviewer_user(self):
		doc = self._resignation(self._flagged())

		doc.set_store_reviewer_roles()

		self.assertEqual(doc.supervisor, self.reviewer_user)
		self.assertEqual(doc.project_manager, self.reviewer_user)
		self.assertEqual(doc.offboarding_officer, self.reviewer_user)
		self.assertEqual(doc.replacement_required, "No")

	def test_resignation_of_unflagged_employee_is_unchanged(self):
		doc = self._resignation(self._unflagged())

		doc.set_store_reviewer_roles()

		self.assertEqual(doc.supervisor, self.manager_user)
		self.assertEqual(doc.project_manager, self.manager_user)

	def test_flagged_user_cannot_change_password(self):
		self._flagged()
		frappe.set_user(self.reviewer_user)
		frappe.local.response = frappe._dict()

		with patch("one_fm.api.v1.authentication._update_password") as update_password, patch(
			"one_fm.api.v1.authentication.frappe.utils.password.check_password"
		):
			update_own_password("current-password", NEW_PASSWORD)

		self.assertEqual(frappe.local.response["status_code"], 403)
		update_password.assert_not_called()

	def test_unflagged_user_reaches_the_password_update(self):
		self._unflagged()
		frappe.set_user(self.other_user)
		frappe.local.response = frappe._dict()

		with patch("one_fm.api.v1.authentication._update_password") as update_password, patch(
			"one_fm.api.v1.authentication.frappe.utils.password.check_password"
		):
			update_own_password("current-password", NEW_PASSWORD)

		update_password.assert_called_once()
