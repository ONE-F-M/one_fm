import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides.employee import EmployeeOverride
from one_fm.overrides.user import unlink_wiki_workspace_from_user
from one_fm.patches.v15_0.delete_wiki_page_access_roles import execute as delete_wiki_page_access_roles

USER = "onboarding.workspace@example.com"
ROLE_ROWS = "ONEFM Document Access Roles Detail"


class TestOnboardingWorkspace(FrappeTestCase):
	def setUp(self):
		if not frappe.db.exists("User", USER):
			frappe.get_doc(
				{"doctype": "User", "email": USER, "first_name": "Onboarding", "send_welcome_email": 0}
			).insert(ignore_permissions=True)
		frappe.db.set_value("User", USER, "default_workspace", None)

	def set_onboarding_workspace(self, workspace):
		frappe.db.set_single_value("HR Settings", "onboarding_workspace", workspace)

	def default_workspace(self):
		return frappe.db.get_value("User", USER, "default_workspace")

	def test_no_default_workspace_when_setting_is_blank(self):
		self.set_onboarding_workspace(None)
		EmployeeOverride.set_default_workspace_for_new_user(frappe._dict(user_id=USER))
		self.assertFalse(self.default_workspace())

	def test_setting_becomes_the_default_workspace(self):
		workspace = frappe.db.get_value("Workspace", {}, "name")
		self.set_onboarding_workspace(workspace)
		EmployeeOverride.set_default_workspace_for_new_user(frappe._dict(user_id=USER))
		self.assertEqual(self.default_workspace(), workspace)

	def test_unlink_leaves_users_alone_when_setting_is_blank(self):
		self.set_onboarding_workspace(None)
		frappe.db.set_value("User", USER, "default_workspace", "Wiki")
		unlink_wiki_workspace_from_user(after_days_of_user_creation=-1)
		self.assertEqual(self.default_workspace(), "Wiki")


class TestDeleteWikiPageAccessRoles(FrappeTestCase):
	def add_row(self, parentfield):
		frappe.get_doc(
			{
				"doctype": ROLE_ROWS,
				"parent": "ONEFM General Setting",
				"parenttype": "ONEFM General Setting",
				"parentfield": parentfield,
				"role": "System Manager",
			}
		).db_insert()

	def count(self, parentfield):
		return frappe.db.count(ROLE_ROWS, {"parent": "ONEFM General Setting", "parentfield": parentfield})

	def test_only_wiki_page_access_rows_are_deleted(self):
		kept = self.count("document_access_roles")
		self.add_row("wiki_page_access")
		self.add_row("document_access_roles")
		delete_wiki_page_access_roles()
		self.assertEqual(self.count("wiki_page_access"), 0)
		self.assertEqual(self.count("document_access_roles"), kept + 1)
