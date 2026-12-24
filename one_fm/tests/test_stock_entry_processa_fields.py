import frappe
from frappe.tests.utils import FrappeTestCase
from unittest.mock import patch

from one_fm.custom.custom_field.stock_entry import get_stock_entry_custom_fields
from one_fm.patches.v15_0 import add_stock_entry_processa_fields

PATCH_PATH = "one_fm.patches.v15_0.add_stock_entry_processa_fields"
ATTRIBUTES = (
	"label",
	"fieldtype",
	"options",
	"insert_after",
	"hidden",
	"allow_on_submit",
	"read_only",
	"no_copy",
)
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


def _custom_field_values(fieldname):
	return frappe.db.get_value(
		"Custom Field", {"dt": "Stock Entry", "fieldname": fieldname}, list(ATTRIBUTES), as_dict=True
	)


class TestStockEntryProcessaFieldDefinitions(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.fields = {f["fieldname"]: f for f in get_stock_entry_custom_fields()["Stock Entry"]}

	def test_both_fields_are_defined_as_specified(self):
		for fieldname, expected in EXPECTED.items():
			self.assertIn(fieldname, self.fields)
			for attribute, value in expected.items():
				self.assertEqual(self.fields[fieldname].get(attribute, 0), value, msg=f"{fieldname}.{attribute}")

	def test_source_has_no_default_so_code_made_entries_have_it_empty(self):
		self.assertFalse(self.fields["custom_source"].get("default"))


class TestStockEntryProcessaFieldsPatch(FrappeTestCase):
	def setUp(self):
		frappe.db.delete(
			"Custom Field", {"dt": "Stock Entry", "fieldname": ("in", tuple(EXPECTED))}
		)

	def test_patch_creates_both_fields(self):
		add_stock_entry_processa_fields.execute()

		for fieldname, expected in EXPECTED.items():
			values = _custom_field_values(fieldname)
			self.assertIsNotNone(values, msg=fieldname)
			for attribute, value in expected.items():
				self.assertEqual(values[attribute] or 0, value or 0, msg=f"{fieldname}.{attribute}")

	def test_patch_can_run_twice(self):
		add_stock_entry_processa_fields.execute()
		add_stock_entry_processa_fields.execute()

		for fieldname in EXPECTED:
			count = frappe.db.count("Custom Field", {"dt": "Stock Entry", "fieldname": fieldname})
			self.assertEqual(count, 1, msg=fieldname)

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
