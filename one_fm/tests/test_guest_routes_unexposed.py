import json
from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase

UNEXPOSED_GUEST_ROUTES = (
	"one_fm.api.v1.authentication.update_password",
	"one_fm.api.v1.authentication.validate_employee_id",
	"one_fm.api.v1.authentication.new_forgot_password",
	"one_fm.api.v1.authentication.get_otp",
	"one_fm.api.v1.authentication.set_password",
	"one_fm.api.v2.authentication.update_password",
	"one_fm.api.v2.authentication.validate_employee_id",
	"one_fm.api.v2.authentication.new_forgot_password",
	"one_fm.api.v2.authentication.get_otp",
	"one_fm.api.v2.authentication.set_password",
	"one_fm.api.v2.authentication.user_login",
	"one_fm.api.v1.flutter.roster.get_staff",
	"one_fm.api.v2.flutter.roster.get_staff",
	"one_fm.api.mobile.authentication.update_password",
	"one_fm.templates.pages.homepage.get_website_info_data",
	"one_fm.templates.pages.homepage.get_website_info_count",
	"one_fm.templates.pages.homepage.get_clients_info",
	"one_fm.templates.pages.homepage.get_jobs_info",
	"one_fm.templates.pages.homepage.add_new_job_applicant",
	"one_fm.templates.pages.homepage.edit_job_applicant",
	"one_fm.templates.pages.homepage.attach_file_to_application",
	"one_fm.templates.pages.homepage.send_contact_email",
	"one_fm.templates.pages.homepage.request_new_quote",
)

LOGIN_ROUTES = (
	"one_fm.one_fm.page.roster.roster.get_staff",
	"one_fm.one_fm.page.roster.roster.get_staff_filters_data",
	"one_fm.one_fm.page.roster.roster.get_post_view",
	"one_fm.api.v1.flutter.roster.get_staff_filters_data",
	"one_fm.api.v1.flutter.roster.get_post_view",
	"one_fm.api.v2.flutter.roster.get_staff_filters_data",
	"one_fm.api.v2.flutter.roster.get_post_view",
	"one_fm.templates.pages.gp_letter_request.validate_gp_letter_request_status",
	"one_fm.templates.pages.gp_letter_request.update_gp_letter_request_status",
	"one_fm.templates.pages.gp_letter_attachment.get_candidates",
	"one_fm.templates.pages.gp_letter_attachment.get_attachment_details",
)

# Refused without read access to Employee Schedule.
ROLE_ROUTES = (
	"one_fm.one_fm.page.roster.roster.get_staff",
	"one_fm.one_fm.page.roster.roster.get_staff_filters_data",
	"one_fm.api.v1.flutter.roster.get_staff_filters_data",
	"one_fm.api.v2.flutter.roster.get_staff_filters_data",
)

# Refused without write access to GP Letter Request.
GP_LETTER_CALLS = (
	("one_fm.templates.pages.gp_letter_request.validate_gp_letter_request_status", {"pid": "x", "gp_status": "Accept"}),
	("one_fm.templates.pages.gp_letter_request.update_gp_letter_request_status", {"pid": "x", "gp_status": "Accept"}),
	("one_fm.templates.pages.gp_letter_attachment.get_candidates", {"pid": "x"}),
	("one_fm.templates.pages.gp_letter_attachment.get_attachment_details", {"data": "{}", "qp_letter": "[]"}),
)
GP_LETTER_DOCTYPES = ("GP Letter", "GP Letter Request", "GP Letter Request Setting")

APP_GUEST_ROUTES = (
	"one_fm.api.v1.authentication.user_login",
	"one_fm.api.v1.authentication.refresh_token",
	"one_fm.api.v1.authentication.forgot_password",
	"one_fm.api.v1.authentication.verify_otp",
	"one_fm.api.v1.authentication.change_password",
	"one_fm.api.v1.authentication.enrollment_status",
)


class TestGuestRoutesUnexposed(FrappeTestCase):
	def test_takeover_and_staff_list_routes_are_not_callable(self):
		for path in UNEXPOSED_GUEST_ROUTES:
			with self.subTest(path=path):
				try:
					method = frappe.get_attr(path)
				except (AttributeError, ImportError):
					continue
				self.assertNotIn(method, frappe.whitelisted)
				self.assertNotIn(method, frappe.guest_methods)

	def test_app_login_and_reset_routes_stay_open_to_guests(self):
		for path in APP_GUEST_ROUTES:
			with self.subTest(path=path):
				self.assertIn(frappe.get_attr(path), frappe.guest_methods)

	def test_roster_and_gp_letter_routes_need_login(self):
		for path in LOGIN_ROUTES:
			with self.subTest(path=path):
				method = frappe.get_attr(path)
				self.assertIn(method, frappe.whitelisted)
				self.assertNotIn(method, frappe.guest_methods)

	def test_roster_routes_refuse_a_user_without_the_role(self):
		user = make_user("roster-no-role-test@example.com")
		for user_name in ("Guest", user):
			with self.set_user(user_name):
				for path in ROLE_ROUTES:
					with self.subTest(path=path, user=user_name), self.assertRaises(frappe.PermissionError):
						frappe.get_attr(path)()

	def test_supervisors_and_managers_still_get_staff_and_filters(self):
		from one_fm.one_fm.page.roster import roster

		for role in ("Shift Supervisor", "Site Supervisor", "Operations Supervisor", "Operations Manager", "Projects Manager"):
			user = make_user(f"roster-{frappe.scrub(role)}-test@example.com", role)
			with self.subTest(role=role), self.set_user(user):
				self.assertIsInstance(roster.get_staff(assigned=1), list)
				with mock.patch("frappe.get_list", return_value=[]):
					self.assertIn("shifts", roster.get_staff_filters_data())

	def test_gp_letter_routes_refuse_a_user_without_the_role(self):
		user = make_user("gp-letter-no-role-test@example.com")
		for user_name in ("Guest", user):
			with self.set_user(user_name):
				for path, args in GP_LETTER_CALLS:
					with self.subTest(path=path, user=user_name), self.assertRaises(frappe.PermissionError):
						frappe.get_attr(path)(**args)

	def test_guest_has_no_rights_on_gp_letter_records(self):
		for doctype in GP_LETTER_DOCTYPES:
			folder = frappe.scrub(doctype)
			with open(frappe.get_app_path("one_fm", "one_fm", "doctype", folder, f"{folder}.json")) as source:
				roles = {row["role"] for row in json.load(source)["permissions"]}
			with self.subTest(doctype=doctype):
				self.assertNotIn("Guest", roles)
				self.assertIn("System Manager", roles)

	def test_public_gp_letter_form_is_off(self):
		with open(frappe.get_app_path("one_fm", "one_fm", "web_form", "gp_letter_request", "gp_letter_request.json")) as source:
			self.assertEqual(json.load(source)["published"], 0)

	def test_old_homepage_address_opens_the_current_one(self):
		from frappe.website.path_resolver import resolve_redirect

		for path in ("homepage", "homepage0"):
			frappe.cache.hdel("website_redirects", path)
			with self.subTest(path=path), self.assertRaises(frappe.Redirect):
				resolve_redirect(path)
			self.assertEqual(frappe.flags.redirect_location, "/home")


def make_user(email, *roles):
	user = frappe.get_doc({"doctype": "User", "email": email, "first_name": "Roster Test", "send_welcome_email": 0, "roles": [{"role": role} for role in roles]})
	return user.insert(ignore_permissions=True).name  # test fixture
