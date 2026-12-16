# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.modules.patch_handler import get_patches_from_app
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.item import get_item_custom_fields
from one_fm.patches.v15_0.mark_deactivated_items import execute

PATCH_MODULE = "one_fm.patches.v15_0.mark_deactivated_items"


class TestItemDeactivationRunsInProcessa(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# The field is made by the real create_custom_fields, which commits. Do it once here,
		# before any test data is written, so the column exists and the rollback is not affected.
		if not frappe.db.has_column("Item", "deactivation_recorded"):
			create_custom_fields(get_item_custom_fields())

	def get_items(self):
		items = frappe.get_all("Item", pluck="name", limit=3)
		if len(items) < 3:
			self.skipTest("Fewer than three Items exist on this site")
		return items

	def set_item(self, item, workflow_state, disabled):
		frappe.db.set_value(
			"Item",
			item,
			{"workflow_state": workflow_state, "disabled": disabled, "deactivation_recorded": 0},
			update_modified=False,
		)

	def run_patch(self):
		with patch(f"{PATCH_MODULE}.create_custom_fields") as mock_create:
			execute()
		return mock_create

	def test_field_is_hidden_read_only_check_after_change_request(self):
		fields = get_item_custom_fields()["Item"]
		field = next(f for f in fields if f["fieldname"] == "deactivation_recorded")

		self.assertEqual(field["fieldtype"], "Check")
		self.assertEqual(field["hidden"], 1)
		self.assertEqual(field["read_only"], 1)
		self.assertEqual(field["no_copy"], 1)
		self.assertEqual(field["insert_after"], "change_request")
		self.assertEqual(field["label"], "Deactivation Recorded")

	def test_change_request_field_is_unchanged(self):
		fields = get_item_custom_fields()["Item"]
		change_request = next(f for f in fields if f["fieldname"] == "change_request")

		self.assertEqual(
			change_request,
			{
				"label": "Change Request",
				"fieldname": "change_request",
				"insert_after": "disabled",
				"fieldtype": "Check",
				"read_only": 1,
				"hidden": 1,
			},
		)
		self.assertEqual(fields[-1]["fieldname"], "deactivation_recorded")
		self.assertEqual(fields[-2]["fieldname"], "change_request")

	def test_patch_creates_the_field_first(self):
		self.get_items()
		mock_create = self.run_patch()

		mock_create.assert_called_once_with(get_item_custom_fields())

	def test_patch_flags_approved_disabled_item(self):
		item = self.get_items()[0]
		self.set_item(item, "Approved", 1)

		self.run_patch()

		self.assertEqual(frappe.db.get_value("Item", item, "deactivation_recorded"), 1)

	def test_patch_leaves_approved_enabled_item_unflagged(self):
		item = self.get_items()[0]
		self.set_item(item, "Approved", 0)

		self.run_patch()

		self.assertEqual(frappe.db.get_value("Item", item, "deactivation_recorded"), 0)

	def test_patch_leaves_draft_disabled_item_unflagged(self):
		item = self.get_items()[0]
		self.set_item(item, "Draft", 1)

		self.run_patch()

		self.assertEqual(frappe.db.get_value("Item", item, "deactivation_recorded"), 0)

	def test_patch_is_rerunnable_with_same_result(self):
		flagged, enabled, draft = self.get_items()
		self.set_item(flagged, "Approved", 1)
		self.set_item(enabled, "Approved", 0)
		self.set_item(draft, "Draft", 1)

		self.run_patch()
		first = [frappe.db.get_value("Item", i, "deactivation_recorded") for i in (flagged, enabled, draft)]
		self.run_patch()
		second = [frappe.db.get_value("Item", i, "deactivation_recorded") for i in (flagged, enabled, draft)]

		self.assertEqual(first, [1, 0, 0])
		self.assertEqual(second, first)

	def test_patch_leaves_modified_untouched(self):
		item = self.get_items()[0]
		self.set_item(item, "Approved", 1)
		modified = frappe.db.get_value("Item", item, "modified")

		self.run_patch()
		self.run_patch()

		self.assertEqual(frappe.db.get_value("Item", item, "deactivation_recorded"), 1)
		self.assertEqual(frappe.db.get_value("Item", item, "modified"), modified)

	def test_patch_is_registered(self):
		patches = [line.split()[0] for line in get_patches_from_app("one_fm")]
		self.assertIn("one_fm.patches.v15_0.mark_deactivated_items", patches)
