# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""Stock Entry process logic runs in the Processa maps, so one_fm carries none of it."""

import importlib
import inspect
from pathlib import Path

import frappe
from frappe.tests.utils import FrappeTestCase


class TestStockEntryProcessaRemoval(FrappeTestCase):
	def test_doc_events_have_no_stock_entry(self):
		self.assertNotIn("Stock Entry", frappe.get_hooks("doc_events", app_name="one_fm"))

	def test_override_doctype_class_has_no_stock_entry(self):
		self.assertNotIn("Stock Entry", frappe.get_hooks("override_doctype_class", app_name="one_fm"))

	def test_doc_methods_stock_entry_cannot_be_imported(self):
		with self.assertRaises(ImportError):
			importlib.import_module("one_fm.api.doc_methods.stock_entry")

	def test_override_module_keeps_only_store_keeper_lookup(self):
		module = importlib.import_module("one_fm.overrides.stock_entry")
		self.assertTrue(callable(getattr(module, "get_store_keeper_warehouses", None)))
		for name in ("alert_item_multiple_entry", "StockEntryOverride", "set_rfm_status"):
			self.assertFalse(hasattr(module, name), name)

	def test_override_module_has_no_raw_sql(self):
		module = importlib.import_module("one_fm.overrides.stock_entry")
		self.assertNotIn("db.sql", inspect.getsource(module))

	def test_transit_log_utils_drops_stock_entry_hook_only(self):
		module = importlib.import_module("one_fm.one_fm.doctype.transit_log.transit_log_utils")
		self.assertFalse(hasattr(module, "update_transit_log_from_stock_entry"))
		self.assertTrue(callable(getattr(module, "_check_and_complete_transit_log", None)))

	def test_stock_entry_js_alerts_on_duplicate_items(self):
		js_path = Path(frappe.get_app_path("one_fm", "public", "js", "doctype_js", "stock_entry.js"))
		source = js_path.read_text()
		self.assertTrue("Same item entered multiple times." in source, "duplicate item alert missing")
		self.assertTrue("validate(frm)" in source, "validate(frm) handler missing")
