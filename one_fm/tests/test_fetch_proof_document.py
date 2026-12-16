import base64
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.api.v1.leave_application import fetch_proof_document

MODULE = "one_fm.api.v1.leave_application"
LEAVE = frappe._dict(employee="HR-EMP-00001", leave_approver="approver@example.com")
OWN_EMPLOYEE = frappe._dict(name="HR-EMP-00001")


def call(file_name=None, own_employee=OWN_EMPLOYEE, file_exists=True):
	file_doc = MagicMock(file_url="/files/a.png", file_type="PNG", name="FILE-1")
	file_doc.get_content.return_value = b"proof"
	kwargs = {"docname": "HR-LAP-1", "doctype": "Leave Application"}
	if file_name is not None:
		kwargs["file_name"] = file_name
	with (
		patch(f"{MODULE}.frappe.db.get_value", return_value=LEAVE),
		patch(f"{MODULE}.get_own_employee", return_value=own_employee),
		patch(f"{MODULE}.log_access_mismatch", return_value=False),
		patch(f"{MODULE}.frappe.db.exists", return_value=file_exists),
		patch(f"{MODULE}.frappe.get_doc", return_value=file_doc),
		patch(f"{MODULE}.frappe.log_error") as log_error,
		patch(f"{MODULE}.frappe.db.commit"),
	):
		frappe.local.response = frappe._dict()
		fetch_proof_document(**kwargs)
	return frappe.local.response, log_error


class TestFetchProofDocument(FrappeTestCase):
	def test_missing_file_name_returns_404_without_error_log(self):
		result, log_error = call()
		self.assertEqual(result["status_code"], 404)
		log_error.assert_not_called()

	def test_empty_file_name_returns_404_without_error_log(self):
		result, log_error = call(file_name="")
		self.assertEqual(result["status_code"], 404)
		log_error.assert_not_called()

	def test_employee_gets_file_content(self):
		result, log_error = call(file_name="a.png")
		self.assertEqual(result["status_code"], 200)
		self.assertEqual(result["data"]["content"], base64.b64encode(b"proof").decode())
		log_error.assert_not_called()

	def test_leave_approver_gets_file_content(self):
		with patch(f"{MODULE}.frappe.session", frappe._dict(user=LEAVE.leave_approver)):
			result, _ = call(file_name="a.png", own_employee=None)
		self.assertEqual(result["status_code"], 200)

	def test_other_user_is_refused_even_without_file_name(self):
		result, log_error = call(own_employee=frappe._dict(name="HR-EMP-99999"))
		self.assertNotIn(result["status_code"], (200, 404))
		log_error.assert_not_called()

	def test_unknown_file_name_returns_404(self):
		result, _ = call(file_name="nope.png", file_exists=False)
		self.assertEqual(result["status_code"], 404)

	def test_unexpected_error_returns_500_and_logs(self):
		with (
			patch(f"{MODULE}.frappe.db.get_value", side_effect=RuntimeError("boom")),
			patch(f"{MODULE}.frappe.log_error") as log_error,
			patch(f"{MODULE}.frappe.db.commit"),
		):
			frappe.local.response = frappe._dict()
			fetch_proof_document(docname="HR-LAP-1", doctype="Leave Application", file_name="a.png")
		self.assertEqual(frappe.local.response["status_code"], 500)
		log_error.assert_called_once()
