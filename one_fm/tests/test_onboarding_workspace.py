import sys
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides.employee import EmployeeOverride
from one_fm.overrides.user import unlink_wiki_workspace_from_user
from one_fm.patches.v15_0.delete_wiki_page_access_roles import execute as delete_wiki_page_access_roles
from one_fm.permissions import gate_wiki_editor, update_wiki_page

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
	def add_row(self, parentfield, role="System Manager"):
		frappe.get_doc(
			{
				"doctype": ROLE_ROWS,
				"parent": "ONEFM General Setting",
				"parenttype": "ONEFM General Setting",
				"parentfield": parentfield,
				"role": role,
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

	def test_wiki_page_access_roles_get_edit_and_create(self):
		self.add_row("wiki_page_access", "HR User")
		module = "one_fm.patches.v15_0.delete_wiki_page_access_roles"
		with (
			patch("frappe.db.exists", return_value=True),
			patch(f"{module}.add_permission") as add_permission,
			patch(f"{module}.update_permission_property") as update_property,
		):
			delete_wiki_page_access_roles()
		self.assertCountEqual(
			[c.args for c in add_permission.call_args_list],
			[("Wiki Page", "HR User"), ("Wiki Page Patch", "HR User")],
		)
		granted = {(c.args[0], c.args[3]) for c in update_property.call_args_list if c.args[1] == "HR User"}
		self.assertEqual(
			granted,
			{(dt, ptype) for dt in ("Wiki Page", "Wiki Page Patch") for ptype in ("read", "write", "create")},
		)
		self.assertEqual(self.count("wiki_page_access"), 0)


class TestWikiEditorGate(FrappeTestCase):
	def setUp(self):
		frappe.local.form_dict = frappe._dict()
		frappe.local.response = frappe._dict()
		self.doc = MagicMock(doctype="Wiki Page")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.form_dict = frappe._dict()

	def open_page(self, write, create, **form_dict):
		frappe.local.form_dict = frappe._dict(form_dict)
		context = frappe._dict(doc=self.doc)
		allowed = {"write": write, "create": create}
		with patch("frappe.has_permission", side_effect=lambda doctype, ptype, **kw: allowed[ptype]):
			gate_wiki_editor(context)
		return context

	def test_permitted_user_keeps_both_buttons_and_editor(self):
		context = self.open_page(True, True, editWiki="1")
		self.assertFalse(context.colocated_css)
		self.assertFalse(self.open_page(True, True, newWiki="Docs").colocated_css)

	def test_buttons_hidden_for_missing_permission(self):
		self.assertIn(".edit-wiki-btn", self.open_page(False, True).colocated_css)
		self.assertNotIn(".add-wiki-btn", self.open_page(False, True).colocated_css)
		self.assertIn(".add-wiki-btn", self.open_page(True, False).colocated_css)
		self.assertNotIn(".edit-wiki-btn", self.open_page(True, False).colocated_css)

	def test_editor_url_blocked_without_permission(self):
		frappe.set_user("Administrator")
		self.assertRaises(frappe.PermissionError, self.open_page, False, True, editWiki="1")
		self.assertRaises(frappe.PermissionError, self.open_page, True, False, newWiki="Docs")

	def test_guest_is_sent_to_login(self):
		frappe.set_user("Guest")
		self.doc.redirect_to_login.side_effect = frappe.Redirect
		self.assertRaises(frappe.Redirect, self.open_page, False, False, editWiki="1")
		self.doc.redirect_to_login.assert_called_once()

	def test_other_pages_untouched(self):
		context = frappe._dict(doc=MagicMock(doctype="Blog Post"))
		gate_wiki_editor(context)
		self.assertFalse(context.colocated_css)

	def test_update_needs_write_or_create(self):
		update = MagicMock(return_value={"route": "wiki/page"})
		wiki_module = MagicMock(update=update)
		with patch.dict(sys.modules, {"wiki.wiki.doctype.wiki_page.wiki_page": wiki_module}):
			with patch("frappe.has_permission", side_effect=frappe.PermissionError):
				self.assertRaises(frappe.PermissionError, update_wiki_page, name="x", content="c", title="t")
				self.assertRaises(frappe.PermissionError, update_wiki_page, name="x", new=True)
			update.assert_not_called()
			with patch("frappe.has_permission", return_value=True) as has_permission:
				update_wiki_page(name="x", content="c", title="t", draft=True)
			has_permission.assert_called_once_with("Wiki Page", "write", doc="x", throw=True)
		update.assert_called_once()
