from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.stock_entry import get_stock_entry_custom_fields
from one_fm.patches.v15_0 import add_stock_entry_processa_fields

PATCH_PATH = "one_fm.patches.v15_0.add_stock_entry_processa_fields"
EXPECTED = {
	"workflow_state": {
		"label": "Workflow State",
		"fieldtype": "Link",
		"options": "Workflow State",
		"insert_after": "stock_entry_type",
		"hidden": 1,
		"allow_on_submit": 1,
		"read_only": 0,
		"no_copy": 1,
	},
	"custom_source": {
		"label": "Source",
		"fieldtype": "Select",
		"options": "\nManual",
		"insert_after": "workflow_state",
		"hidden": 1,
		"allow_on_submit": 0,
		"read_only": 1,
		"no_copy": 1,
	},
}


class TestStockEntryProcessaFieldDefinitions(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.fields = {f["fieldname"]: f for f in get_stock_entry_custom_fields()["Stock Entry"]}

	def test_both_fields_are_defined_as_specified(self):
		for fieldname, expected in EXPECTED.items():
			self.assertIn(fieldname, self.fields)
			for attribute, value in expected.items():
				self.assertEqual(
					self.fields[fieldname].get(attribute, 0), value, msg=f"{fieldname}.{attribute}"
				)

	def test_source_has_no_default_so_code_made_entries_have_it_empty(self):
		self.assertFalse(self.fields["custom_source"].get("default"))


class TestStockEntryProcessaFieldsPatch(FrappeTestCase):
	def test_patch_passes_both_field_definitions(self):
		with patch(f"{PATCH_PATH}.create_custom_fields") as create:
			add_stock_entry_processa_fields.execute()

		(custom_fields,), _kwargs = create.call_args
		passed = {f["fieldname"]: f for f in custom_fields["Stock Entry"]}
		for fieldname, expected in EXPECTED.items():
			for attribute, value in expected.items():
				self.assertEqual(passed[fieldname].get(attribute, 0), value, msg=f"{fieldname}.{attribute}")

	def test_patch_passes_only_the_two_fields_and_updates(self):
		with patch(f"{PATCH_PATH}.create_custom_fields") as create:
			add_stock_entry_processa_fields.execute()

		(custom_fields,), kwargs = create.call_args
		self.assertEqual(list(custom_fields), ["Stock Entry"])
		self.assertEqual([f["fieldname"] for f in custom_fields["Stock Entry"]], list(EXPECTED))
		self.assertIs(kwargs.get("update"), True)

	def test_patch_is_registered_after_model_sync(self):
		patches = frappe.read_file(frappe.get_app_path("one_fm", "patches.txt"))
		post_model_sync = patches.split("[post_model_sync]", 1)[1]
		self.assertIn("one_fm.patches.v15_0.add_stock_entry_processa_fields", post_model_sync)


class TestStockEntryFormMarker(FrappeTestCase):
	def test_form_script_marks_new_entries_as_manual(self):
		source = frappe.read_file(
			frappe.get_app_path("one_fm", "public", "js", "doctype_js", "stock_entry.js")
		)
		self.assertIn("custom_source", source)
		self.assertIn("Manual", source)
