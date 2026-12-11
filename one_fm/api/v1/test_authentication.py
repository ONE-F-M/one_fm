from unittest.mock import patch

from frappe.auth import CookieManager
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils.password import update_password

from one_fm.api.v1 import authentication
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
				}).insert()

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


LOGIN_EMPLOYEE_ID = "TEST-LOGIN-001"
LOGIN_USER = "test_login_one@example.com"
LOGIN_PASSWORD = f"{frappe.generate_hash(length=16)}Aa1!"

_real_db_get_value = frappe.db.get_value


def _db_get_value(doctype, filters=None, *args, **kwargs):
	if doctype == "Employee" and isinstance(filters, dict) and filters.get("employee_id") == LOGIN_EMPLOYEE_ID:
		return LOGIN_USER
	return _real_db_get_value(doctype, filters, *args, **kwargs)


def _user_details():
	# Stands in for the Employee lookup of the session user, so the test needs no full Employee record.
	if frappe.session.user != LOGIN_USER:
		return frappe.session.user, [], None
	employee = frappe._dict(
		name=LOGIN_EMPLOYEE_ID, employee_id=LOGIN_EMPLOYEE_ID, employee_name="Test Login",
		image=None, enrolled=0, designation=None, custom_enable_face_recognition=0, shift_working=0,
	)
	return LOGIN_USER, ["Employee"], employee


class TestUserLoginInProcessToken(FrappeTestCase):
	"""user_login and refresh_token issue the token in the same request, never over HTTP."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.db.exists("User", LOGIN_USER):
			frappe.get_doc({
				"doctype": "User",
				"email": LOGIN_USER,
				"first_name": "Test Login",
				"send_welcome_email": 0,
			}).insert()
		update_password(LOGIN_USER, LOGIN_PASSWORD)
		if not frappe.db.exists("OAuth Client", {"app_name": "OneFM"}):
			oauth_client = frappe.get_doc({
				"doctype": "OAuth Client",
				"app_name": "OneFM",
				"scopes": "all openid",
				"redirect_uris": "http://localhost",
				"default_redirect_uri": "http://localhost",
				"grant_type": "Authorization Code",
				"response_type": "Code",
			})
			oauth_client.insert(ignore_permissions=True)
		cls.client_id = frappe.db.get_value("OAuth Client", {"app_name": "OneFM"}, "client_id")

	def setUp(self):
		frappe.set_user("Guest")
		frappe.db.delete("OAuth Bearer Token", {"user": LOGIN_USER})
		frappe.local.response = frappe._dict()

		# LoginManager reads the web request, which does not exist outside a real request.
		frappe.local.request = Request(EnvironBuilder(path="/api/method/one_fm.api.v1.authentication.user_login", method="POST").get_environ())
		frappe.local.request_ip = "127.0.0.1"
		frappe.local.cookie_manager = CookieManager()

		# requests.post is the call that used to reach the site over HTTP. It is patched on
		# the requests module, which both authentication.py and oauth_bearer_token.py use
		# (the latter no longer imports requests at all).
		post_patch = patch("requests.post")
		self.post = post_patch.start()
		self.addCleanup(post_patch.stop)
		get_value_patch = patch("frappe.db.get_value", side_effect=_db_get_value)
		get_value_patch.start()
		self.addCleanup(get_value_patch.stop)
		details_patch = patch("one_fm.api.v1.authentication.get_current_user_details", side_effect=_user_details)
		details_patch.start()
		self.addCleanup(details_patch.stop)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.delete("OAuth Bearer Token", {"user": LOGIN_USER})

	def login(self, password=LOGIN_PASSWORD):
		frappe.local.response = frappe._dict()
		authentication.user_login(LOGIN_EMPLOYEE_ID, password)
		if frappe.local.response.get("status_code") == 500:
			last_error = frappe.get_all("Error Log", fields=["error"], order_by="creation desc", limit=1)
			self.fail(f"user_login answered 500: {frappe.local.response.get('error')}\n{last_error}")
		return frappe.local.response

	def access_token(self, result):
		token = result["data"]["token"]
		self.assertTrue(token.startswith("Bearer "))
		return token[len("Bearer "):]

	def token_status(self, access_token):
		return frappe.db.get_value("OAuth Bearer Token", access_token, "status")

	def test_login_returns_active_bearer_token_without_http(self):
		result = self.login()

		self.assertEqual(result["status_code"], 200)
		access_token = self.access_token(result)
		self.assertTrue(result["data"]["refresh_token"])
		self.assertEqual(self.token_status(access_token), "Active")
		self.post.assert_not_called()

	def test_second_login_revokes_the_first_token(self):
		first = self.access_token(self.login())
		second = self.access_token(self.login())

		self.assertNotEqual(first, second)
		active = frappe.get_all(
			"OAuth Bearer Token",
			filters={"user": LOGIN_USER, "client": self.client_id, "status": "Active"},
			pluck="name",
		)
		self.assertEqual(active, [second])
		self.assertEqual(self.token_status(first), "Revoked")
		self.post.assert_not_called()

	def test_refresh_token_returns_new_bearer_token_without_http(self):
		login_result = self.login()
		old_access_token = self.access_token(login_result)
		old_refresh_token = login_result["data"]["refresh_token"]

		frappe.local.response = frappe._dict()
		authentication.refresh_token(refresh_token=old_refresh_token)
		result = frappe.local.response

		self.assertEqual(result["status_code"], 200)
		new_access_token = self.access_token(result)
		self.assertNotEqual(new_access_token, old_access_token)
		self.assertEqual(self.token_status(new_access_token), "Active")
		self.post.assert_not_called()

	def test_wrong_password_returns_401_and_creates_no_token(self):
		result = self.login(password=frappe.generate_hash(length=16))

		self.assertEqual(result["status_code"], 401)
		self.assertEqual(result["error_code"], "INVALID_CREDENTIALS")
		self.assertEqual(frappe.db.count("OAuth Bearer Token", {"user": LOGIN_USER}), 0)
		self.post.assert_not_called()
