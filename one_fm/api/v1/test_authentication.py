from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.api.v1.authentication import forgot_password

# Test employee ID -> test user. The Employee lookup is stubbed so the tests do not
# need a full Employee record; everything else in forgot_password runs for real.
EMPLOYEES = {
	"TEST-FP-001": "test_fp_one@example.com",
	"TEST-FP-002": "test_fp_two@example.com",
}

_real_get_value = frappe.get_value


def _get_value(doctype, filters=None, *args, **kwargs):
	if doctype == "Employee" and isinstance(filters, dict) and filters.get("employee_id") in EMPLOYEES:
		return EMPLOYEES[filters["employee_id"]]
	return _real_get_value(doctype, filters, *args, **kwargs)


class TestForgotPasswordLimit(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for i, email in enumerate(EMPLOYEES.values()):
			if not frappe.db.exists("User", email):
				frappe.get_doc({
					"doctype": "User",
					"email": email,
					"first_name": "Test FP",
					"mobile_no": f"9650000000{i}",
					"send_welcome_email": 0,
				}).insert(ignore_permissions=True)

	def setUp(self):
		for email in EMPLOYEES.values():
			frappe.cache.delete(frappe.cache.make_key(f"forgot_password_otp:{email}"))
		frappe.db.delete("Password Reset Token", {"user": ["in", list(EMPLOYEES.values())]})
		frappe.local.response = frappe._dict()

		sms_patch = patch("one_fm.api.v1.authentication.process_2fa_for_sms")
		self.sms = sms_patch.start()
		self.addCleanup(sms_patch.stop)
		get_value_patch = patch("frappe.get_value", side_effect=_get_value)
		get_value_patch.start()
		self.addCleanup(get_value_patch.stop)

	def tearDown(self):
		for email in EMPLOYEES.values():
			frappe.cache.delete(frappe.cache.make_key(f"forgot_password_otp:{email}"))

	def token_count(self, employee_id):
		return frappe.db.count("Password Reset Token", {"user": EMPLOYEES[employee_id]})

	def test_repeat_request_within_window_is_blocked(self):
		forgot_password("TEST-FP-001", "sms")
		self.assertEqual(frappe.local.response["status_code"], 201)

		# Another delivery method is blocked too, not just the one used first. (Email is
		# not exercised: the test users have no Employee record, so email is refused with
		# 400 for a missing personal email before the limit is reached.)
		for source in ("sms", "whatsapp"):
			frappe.local.response = frappe._dict()
			forgot_password("TEST-FP-001", source)
			self.assertEqual(frappe.local.response["status_code"], 429)
			self.assertRegex(frappe.local.response["error"], r"wait \d+ seconds")

		self.assertEqual(self.sms.call_count, 1)
		self.assertEqual(self.token_count("TEST-FP-001"), 1)

	def test_five_rapid_requests_send_one_code(self):
		for _i in range(5):
			forgot_password("TEST-FP-001", "sms")

		self.assertEqual(self.sms.call_count, 1)
		self.assertEqual(self.token_count("TEST-FP-001"), 1)

	def test_code_is_sent_again_after_window(self):
		forgot_password("TEST-FP-001", "sms")
		# The key expires on its own after 60 seconds; deleting it is the same thing.
		frappe.cache.delete(frappe.cache.make_key("forgot_password_otp:" + EMPLOYEES["TEST-FP-001"]))

		frappe.local.response = frappe._dict()
		forgot_password("TEST-FP-001", "sms")
		self.assertEqual(frappe.local.response["status_code"], 201)
		self.assertEqual(self.sms.call_count, 2)
		self.assertEqual(self.token_count("TEST-FP-001"), 2)

	def test_different_employees_both_get_a_code(self):
		forgot_password("TEST-FP-001", "sms")
		self.assertEqual(frappe.local.response["status_code"], 201)

		frappe.local.response = frappe._dict()
		forgot_password("TEST-FP-002", "sms")
		self.assertEqual(frappe.local.response["status_code"], 201)

		self.assertEqual(self.sms.call_count, 2)
		self.assertEqual(self.token_count("TEST-FP-001"), 1)
		self.assertEqual(self.token_count("TEST-FP-002"), 1)
