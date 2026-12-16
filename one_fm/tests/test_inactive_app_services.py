# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""Inactive App Services and services in an Inactive App Service Group are hidden from the app.

Status is read live from the App Service / App Service Group records, never from the
service_status copy held on the user's own User App Service row."""

from unittest import mock

import frappe
from frappe.model.base_document import BaseDocument
from frappe.tests.utils import FrappeTestCase

from one_fm.api.v1 import configuration

TEST_USER = "inactive.app.service.test@example.com"
TEST_EMPLOYEE = "TEST-INACTIVE-SVC-EMP"
GROUP_ON = "Test Inactive Group On"
GROUP_OFF = "Test Inactive Group Off"
SERVICE_A = "Test Inactive Service A"
SERVICE_B = "Test Inactive Service B"
SERVICE_C = "Test Inactive Service C"


class TestInactiveAppServices(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")

		# user_app_service commits; keep the test data inside the test transaction.
		commit = mock.patch("frappe.db.commit")
		commit.start()
		self.addCleanup(commit.stop)

		# No real Employee is created for the test user: ignore only the missing Employee link
		# (other links still validate and fetch_from values such as service_group are still set)
		# and answer the Employee lookup the API makes for the session user.
		real_invalid_links = BaseDocument.get_invalid_links

		def get_invalid_links(doc, *args, **kwargs):
			invalid, cancelled = real_invalid_links(doc, *args, **kwargs)
			return [link for link in invalid if link[0] != "employee"], cancelled

		links = mock.patch.object(BaseDocument, "get_invalid_links", new=get_invalid_links)
		links.start()
		self.addCleanup(links.stop)

		real_get_value = frappe.db.get_value

		def get_value(doctype, *args, **kwargs):
			# Only the API's lookup of the session user's Employee; link/fetch lookups stay real.
			filters = args[0] if args else kwargs.get("filters")
			if doctype == "Employee" and isinstance(filters, dict) and "user_id" in filters:
				return frappe._dict(name=TEST_EMPLOYEE, attendance_by_timesheet=0)
			return real_get_value(doctype, *args, **kwargs)

		employee = mock.patch("frappe.db.get_value", side_effect=get_value)
		employee.start()
		self.addCleanup(employee.stop)

		if not frappe.db.exists("User", TEST_USER):
			frappe.get_doc(
				{"doctype": "User", "email": TEST_USER, "first_name": "Inactive Service Test", "send_welcome_email": 0}
			).insert(ignore_permissions=True)

		self.addCleanup(self._remove_test_data)

		self._make_group(GROUP_ON, "Active")
		self._make_group(GROUP_OFF, "Inactive")
		self._make_service(SERVICE_A, GROUP_ON, "Active", auto_assign=1)
		self._make_service(SERVICE_B, GROUP_ON, "Inactive", auto_assign=1)
		self._make_service(SERVICE_C, GROUP_OFF, "Active", auto_assign=1)

	def _remove_test_data(self):
		# Tests share one transaction, so remove what each test created.
		frappe.db.delete("User App Service Detail", {"parent": TEST_USER})
		frappe.db.delete("User App Service", {"name": TEST_USER})
		frappe.db.delete("App Service", {"name": ["in", [SERVICE_A, SERVICE_B, SERVICE_C]]})
		frappe.db.delete("App Service Group", {"name": ["in", [GROUP_ON, GROUP_OFF]]})

	def _make_group(self, name, status):
		if frappe.db.exists("App Service Group", name):
			frappe.db.set_value("App Service Group", name, "status", status)
			return
		frappe.get_doc(
			{"doctype": "App Service Group", "group_name": name, "icon": "x", "status": status}
		).insert(ignore_permissions=True)

	def _make_service(self, name, group, status, auto_assign=0):
		frappe.get_doc(
			{
				"doctype": "App Service",
				"service": name,
				"icon": "x",
				"service_group": group,
				"status": status,
				"auto_assign": auto_assign,
				"assign_to_non_timesheet_employees": 1,
				"assign_to_timesheet_employees": 1,
			}
		).insert(ignore_permissions=True)

	def _give_user_rows(self, *services):
		"""A User App Service whose own rows all say Active, whatever the service says."""
		doc = frappe.get_doc(
			{
				"doctype": "User App Service",
				"employee": TEST_EMPLOYEE,
				"user": TEST_USER,
				"service_detail": [
					{"service": s, "service_status": "Active", "service_group_status": "Active"}
					for s in services
				],
			}
		)
		doc.insert(ignore_permissions=True)

	def _listed_in_user_list(self):
		frappe.set_user(TEST_USER)
		data = configuration.get_user_app_service()
		frappe.set_user("Administrator")
		return {row["service"] for row in data["service_detail"]}

	def _listed_in_app_service(self):
		frappe.set_user(TEST_USER)
		frappe.local.response = frappe._dict()
		configuration.app_service()
		frappe.set_user("Administrator")
		return {row["name"] for row in frappe.local.response.get("data")}

	def test_active_app_services_reads_live_status(self):
		active = configuration.active_app_services()
		self.assertIn(SERVICE_A, active)
		self.assertNotIn(SERVICE_B, active)  # service Inactive
		self.assertNotIn(SERVICE_C, active)  # group Inactive

	def test_inactive_service_hidden_even_when_user_row_says_active(self):
		self._give_user_rows(SERVICE_A, SERVICE_B)
		listed = self._listed_in_user_list()
		self.assertIn(SERVICE_A, listed)
		self.assertNotIn(SERVICE_B, listed)

		listed = self._listed_in_app_service()
		self.assertIn(SERVICE_A, listed)
		self.assertNotIn(SERVICE_B, listed)

	def test_service_shows_again_when_set_back_to_active(self):
		self._give_user_rows(SERVICE_B)
		self.assertNotIn(SERVICE_B, self._listed_in_user_list())
		self.assertNotIn(SERVICE_B, self._listed_in_app_service())

		frappe.db.set_value("App Service", SERVICE_B, "status", "Active")
		self.assertIn(SERVICE_B, self._listed_in_user_list())
		self.assertIn(SERVICE_B, self._listed_in_app_service())

	def test_inactive_group_hides_its_services(self):
		self._give_user_rows(SERVICE_A, SERVICE_C)
		self.assertNotIn(SERVICE_C, self._listed_in_user_list())
		self.assertNotIn(SERVICE_C, self._listed_in_app_service())

		frappe.db.set_value("App Service Group", GROUP_ON, "status", "Inactive")
		self.assertNotIn(SERVICE_A, self._listed_in_user_list())
		self.assertNotIn(SERVICE_A, self._listed_in_app_service())

		frappe.db.set_value("App Service Group", GROUP_ON, "status", "Active")
		frappe.db.set_value("App Service Group", GROUP_OFF, "status", "Active")
		self.assertIn(SERVICE_A, self._listed_in_user_list())
		self.assertIn(SERVICE_C, self._listed_in_user_list())

	def test_inactive_group_is_not_listed(self):
		frappe.set_user(TEST_USER)
		frappe.local.response = frappe._dict()
		configuration.app_service_group()
		frappe.set_user("Administrator")
		listed = {row["name"] for row in frappe.local.response.get("data")}
		self.assertIn(GROUP_ON, listed)
		self.assertNotIn(GROUP_OFF, listed)

	def test_new_user_gets_only_active_auto_assign_services(self):
		self.assertFalse(frappe.db.exists("User App Service", {"user": TEST_USER}))

		frappe.set_user(TEST_USER)
		frappe.local.response = frappe._dict()
		configuration.user_app_service()
		frappe.set_user("Administrator")

		assigned = {
			row.service
			for row in frappe.get_doc("User App Service", {"user": TEST_USER}).service_detail
		}
		self.assertIn(SERVICE_A, assigned)
		self.assertNotIn(SERVICE_B, assigned)
		self.assertNotIn(SERVICE_C, assigned)
