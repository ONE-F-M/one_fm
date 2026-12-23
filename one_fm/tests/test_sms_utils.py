from unittest.mock import patch

import pyotp
import requests

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.sms_utils import process_2fa_for_sms

TEST_USER = "test_sms_utils@example.com"
BARE_NUMBER = "51234567"
FULL_NUMBER = "96551234567"
OTP_SECRET = "JBSWY3DPEHPK3PXP"
TOKEN = 1
GATEWAY_URL = "https://sms.test.invalid/send"
PASSWORD = "test-secret"
LOG_TITLE = "SMS not sent"


def _http_error(status_code, body):
	reply = requests.Response()
	reply.status_code = status_code
	reply._content = body.encode()
	return requests.HTTPError(response=reply)


class TestProcess2faForSms(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.db.exists("User", TEST_USER):
			frappe.get_doc({
				"doctype": "User",
				"email": TEST_USER,
				"first_name": "Test SMS",
				"send_welcome_email": 0,
			}).insert()
		frappe.db.set_value("User", TEST_USER, "mobile_no", BARE_NUMBER)

		settings = frappe.get_doc("SMS Settings")
		settings.sms_gateway_url = GATEWAY_URL
		settings.message_parameter = "msg"
		settings.receiver_parameter = "mobile"
		settings.use_post = 1
		settings.parameters = []
		settings.append("parameters", {"parameter": "password", "value": PASSWORD})
		settings.save(ignore_permissions=True)

	def setUp(self):
		frappe.db.delete("Error Log", {"method": LOG_TITLE})
		frappe.db.set_single_value("SMS Settings", "use_post", 1)
		frappe.clear_document_cache("SMS Settings", "SMS Settings")
		self.otp = pyotp.HOTP(OTP_SECRET).at(TOKEN)

	def logged_errors(self):
		return frappe.get_all("Error Log", filters={"method": LOG_TITLE}, pluck="error")

	def test_rejected_message_logs_the_gateway_reason_only(self):
		with patch("requests.post", side_effect=_http_error(406, "ERR025: No valid numbers found")):
			result = process_2fa_for_sms(TEST_USER, TOKEN, OTP_SECRET)

		self.assertFalse(result["token_delivery"])
		errors = self.logged_errors()
		self.assertEqual(len(errors), 1)
		self.assertIn("ERR025", errors[0])
		self.assertIn("406", errors[0])
		self.assertIn("******4567", errors[0])
		self.assertNotIn(self.otp, errors[0])
		self.assertNotIn(FULL_NUMBER, errors[0])
		self.assertNotIn(BARE_NUMBER, errors[0])
		self.assertNotIn(PASSWORD, errors[0])

	def test_code_and_number_echoed_by_the_gateway_are_hidden(self):
		body = f"ERR025: rejected {FULL_NUMBER} message {self.otp}"
		with patch("requests.post", side_effect=_http_error(406, body)):
			process_2fa_for_sms(TEST_USER, TOKEN, OTP_SECRET)

		errors = self.logged_errors()
		self.assertEqual(len(errors), 1)
		self.assertNotIn(self.otp, errors[0])
		self.assertNotIn(FULL_NUMBER, errors[0])

	def test_network_failure_logs_the_error_type_only(self):
		with patch("requests.post", side_effect=requests.ConnectionError(f"{PASSWORD} {FULL_NUMBER}")):
			result = process_2fa_for_sms(TEST_USER, TOKEN, OTP_SECRET)

		self.assertFalse(result["token_delivery"])
		errors = self.logged_errors()
		self.assertIn("ConnectionError", errors[0])
		self.assertNotIn(PASSWORD, errors[0])
		self.assertNotIn(FULL_NUMBER, errors[0])

	def test_accepted_message_is_delivered_to_the_normalized_number(self):
		with patch("requests.post") as post:
			result = process_2fa_for_sms(TEST_USER, TOKEN, OTP_SECRET)

		self.assertTrue(result["token_delivery"])
		self.assertEqual(self.logged_errors(), [])
		post.assert_called_once()
		args = post.call_args.kwargs
		self.assertEqual(post.call_args.args[0], GATEWAY_URL)
		self.assertEqual(args["timeout"], 10)
		self.assertEqual(args["data"]["mobile"], FULL_NUMBER)
		self.assertEqual(args["data"]["password"], PASSWORD)
		self.assertIn(self.otp, args["data"]["msg"])

	def test_get_gateway_sends_the_arguments_as_query_params(self):
		frappe.db.set_single_value("SMS Settings", "use_post", 0)
		frappe.clear_document_cache("SMS Settings", "SMS Settings")

		with patch("requests.get") as get, patch("requests.post") as post:
			result = process_2fa_for_sms(TEST_USER, TOKEN, OTP_SECRET)

		self.assertTrue(result["token_delivery"])
		post.assert_not_called()
		self.assertEqual(get.call_args.kwargs["params"]["mobile"], FULL_NUMBER)
		self.assertEqual(get.call_args.kwargs["timeout"], 10)
