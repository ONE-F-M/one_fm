# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""The index patch indexes a large Link-to-DocType column, skips a covered or small one, and is idempotent."""

from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0 import index_doctype_link_fields as patch

PLAIN, COVERED = "Index Link Plain", "Index Link Covered"
LARGE = 10**6


def make_doctype(name: str, **extra) -> None:
	link = {"fieldname": "target", "fieldtype": "Link", "label": "Target", "options": "DocType", **extra}
	frappe.get_doc(
		{
			"doctype": "DocType",
			"name": name,
			"module": "Core",
			"custom": 1,
			"autoname": "hash",
			"fields": [link],
			"permissions": [{"role": "System Manager", "read": 1}],
		}
	).insert()


def setter(name: str):
	filters = {"doc_type": name, "field_name": "target", "property": "search_index"}
	return frappe.db.exists("Property Setter", filters)


def run_patch(large: tuple = (PLAIN, COVERED)) -> None:
	with mock.patch.object(
		frappe.db, "estimate_count", side_effect=lambda doctype: LARGE if doctype in large else 0
	):
		patch.execute()


class TestIndexDoctypeLinkFields(FrappeTestCase):
	def setUp(self):
		self.cleanup()
		make_doctype(PLAIN)
		make_doctype(COVERED, search_index=1)
		frappe.db.commit()
		self.addCleanup(self.cleanup)

	def cleanup(self):
		for name in (PLAIN, COVERED):
			frappe.db.delete("Property Setter", {"doc_type": name})
			if frappe.db.exists("DocType", name):
				frappe.delete_doc("DocType", name, force=True, ignore_permissions=True)  # test cleanup
			frappe.db.sql_ddl(f"DROP TABLE IF EXISTS `tab{name}`")
		frappe.clear_cache()
		frappe.db.commit()

	def test_a_large_column_without_an_index_gets_one(self):
		self.assertFalse(patch.has_leading_index(PLAIN, "target"))
		run_patch()
		self.assertTrue(patch.has_leading_index(PLAIN, "target"))
		self.assertTrue(setter(PLAIN))

	def test_a_column_that_already_has_an_index_is_left_alone(self):
		self.assertTrue(patch.has_leading_index(COVERED, "target"))
		run_patch()
		self.assertFalse(setter(COVERED))

	def test_a_small_table_is_left_alone(self):
		run_patch(large=())
		self.assertFalse(patch.has_leading_index(PLAIN, "target"))
		self.assertFalse(setter(PLAIN))

	def test_a_second_run_changes_nothing(self):
		run_patch()
		before = frappe.db.get_value("Property Setter", setter(PLAIN), "modified")
		run_patch()
		self.assertEqual(frappe.db.get_value("Property Setter", setter(PLAIN), "modified"), before)
