# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import frappe
from frappe.modules.patch_handler import get_patches_from_app
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.item import get_item_custom_fields
from one_fm.patches.v15_0.add_item_deactivation_recorded import execute

OLD_MODIFIED = "2020-01-01 00:00:00.000000"


def make_item(code, workflow_state, disabled):
	item_group = frappe.db.get_value("Item Group", {}, "name")
	if not item_group:
		item_group = "All Item Groups"
		root = frappe.get_doc({"doctype": "Item Group", "item_group_name": item_group, "is_group": 1})
		root.flags.ignore_mandatory = True
		root.insert(ignore_permissions=True)
	doc = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": code,
			"item_name": code,
			"description": code,
			"item_group": item_group,
			"stock_uom": frappe.db.get_value("UOM", {}, "name") or "Nos",
		}
	)
	doc.flags.ignore_links = True
	doc.flags.ignore_mandatory = True
	doc.insert(ignore_permissions=True)
	frappe.db.set_value(
		"Item",
		doc.name,
		{"workflow_state": workflow_state, "disabled": disabled, "modified": OLD_MODIFIED},
		update_modified=False,
	)
	return doc.name


class TestItemDeactivationRecorded(FrappeTestCase):
	def test_custom_field_definition(self):
		fields = get_item_custom_fields()["Item"]
		field = next(f for f in fields if f["fieldname"] == "deactivation_recorded")

		self.assertEqual(field["fieldtype"], "Check")
		self.assertEqual(field["hidden"], 1)
		self.assertEqual(field["read_only"], 1)
		self.assertEqual(field["no_copy"], 1)
		self.assertEqual(field["insert_after"], "change_request")

	def test_patch_creates_the_field(self):
		execute()

		self.assertTrue(frappe.db.exists("Custom Field", "Item-deactivation_recorded"))
		self.assertTrue(frappe.get_meta("Item").has_field("deactivation_recorded"))

	def test_patch_marks_only_approved_disabled_items(self):
		execute()
		approved_disabled = make_item("TEST-DEACT-APPROVED-DISABLED", "Approved", 1)
		approved_enabled = make_item("TEST-DEACT-APPROVED-ENABLED", "Approved", 0)
		draft_disabled = make_item("TEST-DEACT-DRAFT-DISABLED", "Draft", 1)

		execute()

		self.assertEqual(frappe.db.get_value("Item", approved_disabled, "deactivation_recorded"), 1)
		self.assertEqual(frappe.db.get_value("Item", approved_enabled, "deactivation_recorded"), 0)
		self.assertEqual(frappe.db.get_value("Item", draft_disabled, "deactivation_recorded"), 0)

	def test_patch_keeps_modified_and_is_rerunnable(self):
		execute()
		approved_disabled = make_item("TEST-DEACT-RERUN-DISABLED", "Approved", 1)
		approved_enabled = make_item("TEST-DEACT-RERUN-ENABLED", "Approved", 0)
		modified = frappe.db.get_value("Item", approved_disabled, "modified")
		self.assertEqual(modified.year, 2020)

		execute()
		execute()

		self.assertEqual(frappe.db.get_value("Item", approved_disabled, "deactivation_recorded"), 1)
		self.assertEqual(frappe.db.get_value("Item", approved_enabled, "deactivation_recorded"), 0)
		self.assertEqual(frappe.db.get_value("Item", approved_disabled, "modified"), modified)

	def test_patch_is_registered(self):
		patches = [line.split()[0] for line in get_patches_from_app("one_fm")]
		self.assertIn("one_fm.patches.v15_0.add_item_deactivation_recorded", patches)
