# Copyright (c) 2020, ONE FM and Contributors
# See license.txt
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.backfill_operations_site_project_manager import execute as backfill_project_manager

PREFIX = "_Test WI5674 "


class TestOperationsSite(FrappeTestCase):
	"""Operations Site carries the Project Manager of its Project (WI-005674, HD 1973289)."""

	def setUp(self):
		# inserting a Project emails the project team; no mail account is needed here
		sendmail = patch("frappe.sendmail")
		sendmail.start()
		self.addCleanup(sendmail.stop)

		managers = frappe.get_all(
			"Employee",
			filters={"status": "Active", "employee_name": ["is", "set"]},
			fields=["name", "employee_name"],
			order_by="name asc",
			limit=2,
		)
		if len(managers) < 2:
			self.skipTest("Needs two Active employees to act as project managers")
		self.manager_a, self.manager_b = managers
		self.location = self.make_location()

	def make_location(self):
		name = PREFIX + "Location"
		if not frappe.db.exists("Location", name):
			frappe.get_doc({
				"doctype": "Location",
				"location_name": name,
				"latitude": 29.3759,
				"longitude": 47.9774,
				"geofence_radius": 100,
			}).insert(ignore_permissions=True)
		return name

	def make_project(self, label, manager=None):
		return frappe.get_doc({
			"doctype": "Project",
			"project_name": PREFIX + label,
			"project_type": "Internal",
			"is_active": "Yes",
			"project_manager": manager.name if manager else None,
		}).insert(ignore_permissions=True, ignore_mandatory=True)

	def make_site(self, label, project):
		return frappe.get_doc({
			"doctype": "Operations Site",
			"site_name": PREFIX + label,
			"project": project.name,
			"site_location": self.location,
			"status": "Inactive",
			"poc": [{"visit_frequency": "Daily"}],
		}).insert(ignore_permissions=True, ignore_mandatory=True)

	def site_manager(self, site_name):
		return frappe.db.get_value(
			"Operations Site", site_name, ["project_manager", "project_manager_name"], as_dict=True
		)

	def set_project_manager(self, project, manager):
		project.reload()
		project.project_manager = manager.name if manager else None
		project.save(ignore_permissions=True)

	def test_project_manager_field_is_a_standard_filter_ignoring_user_permissions(self):
		field = frappe.get_meta("Operations Site").get_field("project_manager")
		self.assertEqual(field.options, "Employee")
		self.assertTrue(field.in_standard_filter)
		# without this the blanket Employee user permission would hide other managers' sites
		self.assertTrue(field.ignore_user_permissions)

	def test_new_site_gets_manager_from_project(self):
		project = self.make_project("new site", self.manager_a)
		site = self.make_site("new site", project)

		values = self.site_manager(site.name)
		self.assertEqual(values.project_manager, self.manager_a.name)
		self.assertEqual(values.project_manager_name, self.manager_a.employee_name)

	def test_changing_project_manager_updates_all_sites(self):
		project = self.make_project("change", self.manager_a)
		sites = [self.make_site("change 1", project).name, self.make_site("change 2", project).name]

		self.set_project_manager(project, self.manager_b)

		for site_name in sites:
			values = self.site_manager(site_name)
			self.assertEqual(values.project_manager, self.manager_b.name)
			self.assertEqual(values.project_manager_name, self.manager_b.employee_name)

		filtered = frappe.get_all(
			"Operations Site",
			filters={"project_manager": self.manager_b.name, "project": project.name},
			pluck="name",
		)
		self.assertCountEqual(filtered, sites)

	def test_clearing_project_manager_clears_sites(self):
		project = self.make_project("clear", self.manager_a)
		site = self.make_site("clear", project)

		self.set_project_manager(project, None)

		values = self.site_manager(site.name)
		self.assertFalse(values.project_manager)
		self.assertFalse(values.project_manager_name)

	def test_patch_backfills_existing_sites(self):
		with_manager = self.make_project("patch with", self.manager_a)
		without_manager = self.make_project("patch without")
		site_with = self.make_site("patch with", with_manager).name
		site_without = self.make_site("patch without", without_manager).name

		# simulate sites created before the fields existed
		for site_name in (site_with, site_without):
			frappe.db.set_value(
				"Operations Site", site_name, {"project_manager": None, "project_manager_name": None}
			)

		backfill_project_manager()

		values = self.site_manager(site_with)
		self.assertEqual(values.project_manager, self.manager_a.name)
		self.assertEqual(values.project_manager_name, self.manager_a.employee_name)

		values = self.site_manager(site_without)
		self.assertFalse(values.project_manager)
		self.assertFalse(values.project_manager_name)
