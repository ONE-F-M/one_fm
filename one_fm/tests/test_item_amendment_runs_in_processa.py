# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import frappe
from frappe.modules.patch_handler import get_patches_from_app
from frappe.tests.utils import FrappeTestCase

import one_fm.utils
from one_fm.patches.v15_0.clear_item_change_requests import execute
from one_fm.utils import validate_item


class TestItemAmendmentRunsInProcessa(FrappeTestCase):
	def test_backend_amendment_method_is_gone(self):
		self.assertFalse(hasattr(one_fm.utils, "change_item_details"))

	def test_validate_item_keeps_the_change_request(self):
		doc = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": "TEST-ITEM-AMENDMENT",
				"description": "Test item",
				"change_request": 1,
			}
		)
		validate_item(doc, "validate")

		self.assertEqual(doc.change_request, 1)

	def test_patch_clears_change_requests_and_is_rerunnable(self):
		item = frappe.db.get_value("Item", {}, "name")
		if not item:
			self.skipTest("No Item exists on this site")
		modified = frappe.db.get_value("Item", item, "modified")
		frappe.db.set_value("Item", item, "change_request", 1, update_modified=False)

		execute()
		execute()

		self.assertEqual(frappe.db.count("Item", {"change_request": 1}), 0)
		self.assertEqual(frappe.db.get_value("Item", item, "modified"), modified)

	def test_patch_is_registered(self):
		patches = [line.split()[0] for line in get_patches_from_app("one_fm")]
		self.assertIn("one_fm.patches.v15_0.clear_item_change_requests", patches)
