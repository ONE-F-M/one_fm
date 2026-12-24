"""The mobile API that lets an employee apply for leave."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.api.v1 import leave_application as api


class TestLeaveCreateApi(FrappeTestCase):
	def _create(self, error):
		def exists(doctype, *args, **kwargs):
			return doctype == "Leave Type"

		frappe.local.response = frappe._dict()
		with (
			patch.object(api, "check_own_employee", return_value=True),
			patch.object(api, "check_if_backdate_allowed", return_value=True),
			patch.object(api, "proof_document_required_for_leave_type", return_value=False),
			patch.object(api, "get_approver", return_value="HR-EMP-APPROVER"),
			patch.object(frappe.db, "get_value", return_value="someone@example.com"),
			patch.object(frappe.db, "exists", side_effect=exists),
			patch.object(api, "new_leave_application", side_effect=error),
			patch.object(frappe, "log_error") as log_error,
			patch.object(frappe.db, "commit"),
			patch.object(frappe.db, "rollback") as rollback,
		):
			api.create_new_leave_application("EMP-1", "2030-01-10", "2030-01-12", "Annual Leave", "Holiday")
		return frappe.local.response, log_error, rollback

	def test_validation_refusal_returns_400_without_error_log(self):
		result, log_error, rollback = self._create(
			frappe.ValidationError("Please ensure that a Reliever is set")
		)

		self.assertEqual(result["status_code"], 400)
		self.assertIn("Reliever", result["error"])
		log_error.assert_not_called()
		rollback.assert_called_once()

	def test_refusal_reason_is_plain_text(self):
		result, _, _ = self._create(frappe.ValidationError("<div>The days are <b>holidays</b></div>"))

		self.assertEqual(result["status_code"], 400)
		self.assertIn("holidays", result["error"])
		self.assertNotIn("<", result["error"])

	def test_unexpected_error_returns_500_and_logs(self):
		result, log_error, _ = self._create(RuntimeError("boom"))

		self.assertEqual(result["status_code"], 500)
		log_error.assert_called_once()
