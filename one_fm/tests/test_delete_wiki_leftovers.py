from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.delete_wiki_leftovers import WIKI_DOCTYPES, execute

USER = "wiki.leftovers@example.com"


class TestDeleteWikiLeftovers(FrappeTestCase):
	def setUp(self):
		for role in ("Wiki Approver", "Wiki Editor"):
			if not frappe.db.exists("Role", role):
				frappe.get_doc({"doctype": "Role", "role_name": role}).insert(ignore_permissions=True)
		if not frappe.db.exists("User", USER):
			frappe.get_doc(
				{"doctype": "User", "email": USER, "first_name": "Leftovers", "send_welcome_email": 0}
			).insert(ignore_permissions=True)
		frappe.get_doc("User", USER).add_roles("Wiki Approver", "System Manager")
		self.wiki_file = self.make_file("Wiki Page")
		self.other_file = self.make_file("ToDo")
		frappe.get_doc(
			{
				"doctype": "Property Setter",
				"doctype_or_field": "DocType",
				"doc_type": "Wiki Page",
				"property": "title_field",
				"value": "title",
			}
		).db_insert()
		frappe.get_doc(
			{"doctype": "Custom Field", "dt": "Wiki Page", "fieldname": "leftover", "fieldtype": "Data"}
		).db_insert()

	def make_file(self, attached_to_doctype):
		return (
			frappe.get_doc(
				{
					"doctype": "File",
					"file_name": f"{frappe.generate_hash(length=8)}.txt",
					"content": frappe.generate_hash(length=8),
					"attached_to_doctype": attached_to_doctype,
					"attached_to_name": "x",
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def test_wiki_leftovers_are_deleted_and_the_rest_is_kept(self):
		self.assertTrue(frappe.db.exists("Has Role", {"parent": USER, "role": "Wiki Approver"}))
		self.assertTrue(frappe.db.exists("Has Role", {"parent": USER, "role": "System Manager"}))

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", {"dt": "Wiki Page"}))
		self.assertFalse(frappe.db.exists("Property Setter", {"doc_type": "Wiki Page"}))
		self.assertFalse(frappe.db.exists("File", self.wiki_file))
		self.assertFalse(frappe.db.exists("Role", {"name": ("like", "Wiki %")}))
		self.assertFalse(frappe.db.exists("Has Role", {"role": ("like", "Wiki %")}))

		self.assertTrue(frappe.db.exists("File", self.other_file))
		self.assertTrue(frappe.db.exists("Has Role", {"parent": USER, "role": "System Manager"}))

	def test_files_are_deleted_after_the_wiki_doctypes_are_gone(self):
		get_doc = frappe.get_doc

		def get_doc_without_wiki(*args, **kwargs):
			if args and args[0] in WIKI_DOCTYPES:
				raise ImportError(f"Module import failed for {args[0]}")
			return get_doc(*args, **kwargs)

		with patch("frappe.get_doc", side_effect=get_doc_without_wiki):
			execute()

		self.assertFalse(frappe.db.exists("File", self.wiki_file))

	def test_it_runs_on_a_site_with_nothing_left(self):
		execute()
		execute()
		self.assertFalse(frappe.db.exists("Role", {"name": ("like", "Wiki %")}))
