# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and Contributors
# See license.txt
import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.backfill_operations_site_project_manager import execute as backfill_project_manager

SITE = "Operations Site"
PREFIX = "WI5674 "


class TestOperationsSite(FrappeTestCase):
	"""Operations Site carries the Project Manager of its Project (WI-005674)."""

	def setUp(self):
		self.manager_a = self.make_employee("manager a")
		self.manager_b = self.make_employee("manager b")
		self.name_a = frappe.db.get_value("Employee", self.manager_a, "employee_name")
		self.name_b = frappe.db.get_value("Employee", self.manager_b, "employee_name")
		self.location = self.make_location()

	def make_employee(self, label):
		existing = frappe.db.get_value("Employee", {"first_name": PREFIX + label})
		if existing:
			return existing
		company = frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {})
		employee = frappe.get_doc({
			"doctype": "Employee",
			"first_name": PREFIX + label,
			"gender": frappe.db.get_value("Gender", {}) or "Male",
			"date_of_birth": "1990-01-01",
			"date_of_joining": frappe.utils.today(),
			"company": company,
			"employee_name": PREFIX + label,
		})
		# Employee validation depends on HR custom fields; only a bare record is needed as a manager
		employee.flags.ignore_mandatory = True
		employee.flags.ignore_validate = True
		employee.insert(ignore_permissions=True)
		return employee.name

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
		project = frappe.get_doc({
			"doctype": "Project",
			"project_name": PREFIX + label,
			"project_manager": manager,
		}).insert(ignore_permissions=True, ignore_mandatory=True)
		return project

	def make_site(self, label, project):
		return frappe.get_doc({
			"doctype": SITE,
			"site_name": PREFIX + label,
			"project": project.name,
			"site_location": self.location,
			"status": "Inactive",
			"poc": [{"visit_frequency": "Daily"}],
		}).insert(ignore_permissions=True)

	def site_manager(self, site):
		return frappe.db.get_value(SITE, site.name, ["project_manager", "project_manager_name"], as_dict=True)

	def test_new_site_gets_manager_from_project(self):
		project = self.make_project("new site", self.manager_a)
		site = self.make_site("new site", project)
		values = self.site_manager(site)
		self.assertEqual(values.project_manager, self.manager_a)
		self.assertEqual(values.project_manager_name, self.name_a)

	def test_changing_project_manager_updates_all_sites(self):
		project = self.make_project("change", self.manager_a)
		sites = [self.make_site("change 1", project), self.make_site("change 2", project)]

		project.reload()
		project.project_manager = self.manager_b
		project.save(ignore_permissions=True)

		for site in sites:
			values = self.site_manager(site)
			self.assertEqual(values.project_manager, self.manager_b)
			self.assertEqual(values.project_manager_name, self.name_b)

		# filtering the list by manager returns exactly the sites of that manager's projects
		filtered = frappe.get_all(SITE, filters={"project_manager": self.manager_b, "project": project.name}, pluck="name")
		self.assertCountEqual(filtered, [site.name for site in sites])
		self.assertFalse(frappe.get_all(SITE, filters={"project_manager": self.manager_a, "project": project.name}))

	def test_clearing_project_manager_clears_sites(self):
		project = self.make_project("clear", self.manager_a)
		site = self.make_site("clear", project)

		project.reload()
		project.project_manager = None
		project.project_manager_name = None
		project.save(ignore_permissions=True)

		values = self.site_manager(site)
		self.assertFalse(values.project_manager)
		self.assertFalse(values.project_manager_name)

	def test_patch_backfills_sites_and_leaves_sites_without_manager_empty(self):
		with_manager = self.make_project("patch with", self.manager_a)
		without_manager = self.make_project("patch without")
		site_with = self.make_site("patch with", with_manager)
		site_without = self.make_site("patch without", without_manager)

		# simulate sites that existed before the fields were added
		frappe.db.set_value(SITE, {"name": ("in", [site_with.name, site_without.name])}, {
			"project_manager": None,
			"project_manager_name": None,
		})

		backfill_project_manager()

		values = self.site_manager(site_with)
		self.assertEqual(values.project_manager, self.manager_a)
		self.assertEqual(values.project_manager_name, frappe.db.get_value("Project", with_manager.name, "project_manager_name") or "")
		values = self.site_manager(site_without)
		self.assertFalse(values.project_manager)
		self.assertFalse(values.project_manager_name)
