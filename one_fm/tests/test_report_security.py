"""Report roles and report queries."""

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0 import remove_employee_role_from_reports as patch_roles
from one_fm.tests.test_api_lookup_security import _seed


class TestReportRoles(FrappeTestCase):
	def test_report_files_do_not_grant_employee(self):
		for report, roles in patch_roles.REPORT_ROLES.items():
			with self.subTest(report=report):
				module = frappe.db.get_value("Report", report, "module")
				path = frappe.get_module_path(module, "report", frappe.scrub(report), f"{frappe.scrub(report)}.json")
				granted = {row["role"] for row in frappe.get_file_json(path)["roles"]}
				self.assertFalse(granted & set(roles))

	def test_patch_clears_custom_roles(self):
		custom = frappe.db.get_value("Custom Role", {"report": "Issue Type"}) or _seed(
			"Custom Role", "Issue Type Roles", report="Issue Type"
		)
		for role in ("Employee", "Support Team"):
			_seed("Has Role", f"Report {role}", parent=custom, parenttype="Custom Role", role=role)
		patch_roles.execute()
		left = frappe.get_all("Has Role", {"parent": custom, "parenttype": "Custom Role"}, pluck="role")
		self.assertNotIn("Employee", left)
		self.assertIn("Support Team", left)
