# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Quotation Comparison Sheet process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase


SCRIPTS = {
	"Assign Quotation Comparison Sheet Step": """# A Purchase User submits the sheet; only a Purchase Manager can cancel it.
result["assigned_user"] = ""
result["assigned_role"] = {"Draft": "Purchase User", "Submitted": "Purchase Manager"}.get(doc.workflow_state, "")
""",
	"Add Awarded Items to Request for Purchase": """# Adds each awarded row to the Request for Purchase's Items to Order, as the sheet's submit did.
# The Request for Purchase is saved once at the end. When every awarded quotation item is already
# on Items to Order (a Retry after that save went through), nothing is added again.
if doc.items and doc.request_for_purchase:
	rfp = frappe.get_doc("Request for Purchase", doc.request_for_purchase)
	on_rfp = {d.quotation_item for d in rfp.items_to_order if d.quotation_item}
	awarded = {item.quotation_item for item in doc.items if item.quotation_item}
	if not awarded or not awarded.issubset(on_rfp):
		for item in doc.items:
			row = rfp.append("items_to_order")
			row.item_name = item.item_name
			row.description = item.description
			row.uom = item.uom
			row.qty_requested = item.qty
			row.qty = item.qty
			row.item_code = item.item_code
			row.t_warehouse = item.t_warehouse
			row.quotation = item.quotation
			row.quotation_item = item.quotation_item
			row.rate = frappe.db.get_value("Supplier Quotation Item", item.quotation_item, "rate")
			row.delivery_date = frappe.db.get_value("Supplier Quotation", item.quotation, "valid_till")
		rfp.save()
""",
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": "Quotation Comparison Sheet",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	with patch("frappe.msgprint"):
		exec(SCRIPTS[script_name], namespace)
	return result


def sheet(**kw):
	doc = frappe.new_doc("Quotation Comparison Sheet")
	doc.name = "QCO-PROCESSA-TEST-1"
	doc.update(kw)
	return doc


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestAssignQuotationComparisonSheetStep(FrappeTestCase):
	def test_draft_goes_to_purchase_user(self):
		result = run("Assign Quotation Comparison Sheet Step", sheet(workflow_state="Draft"))
		self.assertEqual(result["assigned_role"], "Purchase User")

	def test_submitted_goes_to_purchase_manager(self):
		result = run("Assign Quotation Comparison Sheet Step", sheet(workflow_state="Submitted"))
		self.assertEqual(result["assigned_role"], "Purchase Manager")


class TestAddAwardedItemsToRequestForPurchase(FrappeTestCase):
	def setUp(self):
		self.rfp = frappe.new_doc("Request for Purchase")
		self.rfp.name = "RFP-PROCESSA-TEST-1"
		self.rfp.save = MagicMock()
		self.sheet = sheet(request_for_purchase=self.rfp.name)
		self.sheet.append("items", {"item_name": "Pen", "qty": 2, "quotation": "SQ-1", "quotation_item": "SQI-1"})
		self.sheet.append("items", {"item_name": "Ink", "qty": 5, "quotation": "SQ-1", "quotation_item": "SQI-2"})

	def run_script(self):
		real_get_value = frappe.db.get_value
		values = {"Supplier Quotation Item": 7, "Supplier Quotation": "2026-12-31"}

		def get_value(doctype, *args, **kwargs):
			# Frappe itself reads DocType while building child rows; only the script's reads are faked.
			if doctype in values:
				return values[doctype]
			return real_get_value(doctype, *args, **kwargs)

		with patch("frappe.get_doc", return_value=self.rfp) as get_doc, patch("frappe.db.get_value", side_effect=get_value):
			run("Add Awarded Items to Request for Purchase", self.sheet)
		get_doc.assert_called_once_with("Request for Purchase", self.rfp.name)

	def test_awarded_rows_are_appended_once(self):
		self.run_script()
		self.assertEqual([r.item_name for r in self.rfp.items_to_order], ["Pen", "Ink"])
		self.assertEqual([r.qty for r in self.rfp.items_to_order], [2, 5])
		self.assertEqual(self.rfp.items_to_order[0].rate, 7)
		self.rfp.save.assert_called_once_with()

	def test_the_rfp_is_saved_without_ignore_permissions(self):
		self.run_script()
		self.assertNotIn("ignore_permissions", self.rfp.save.call_args.kwargs)

	def test_a_second_run_appends_nothing(self):
		self.run_script()
		self.run_script()
		self.assertEqual(len(self.rfp.items_to_order), 2)
		self.rfp.save.assert_called_once_with()

	def test_a_sheet_with_no_request_for_purchase_does_nothing(self):
		self.sheet.request_for_purchase = None
		with patch("frappe.get_doc") as get_doc:
			run("Add Awarded Items to Request for Purchase", self.sheet)
		get_doc.assert_not_called()
