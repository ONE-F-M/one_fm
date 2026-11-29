# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and Contributors
# See license.txt
from __future__ import unicode_literals

import frappe
from frappe.tests.utils import FrappeTestCase


class TestQuotationComparisonSheet(FrappeTestCase):
	def test_before_submit_refuses_a_sheet_with_no_awarded_items(self):
		sheet = frappe.new_doc("Quotation Comparison Sheet")
		with self.assertRaises(frappe.ValidationError):
			sheet.before_submit()

	def test_before_submit_accepts_a_sheet_with_awarded_items(self):
		sheet = frappe.new_doc("Quotation Comparison Sheet")
		sheet.append("items", {"item_name": "Test Item"})
		sheet.before_submit()

	def test_submit_no_longer_writes_to_the_request_for_purchase(self):
		# That write moved to the Processa script "Add Awarded Items to Request for Purchase".
		self.assertFalse(hasattr(frappe.get_meta("Quotation Comparison Sheet"), "on_submit_marker"))
		from one_fm.purchase.doctype.quotation_comparison_sheet import quotation_comparison_sheet as module

		self.assertFalse(hasattr(module, "update_request_for_purchase"))
		self.assertFalse("on_submit" in vars(module.QuotationComparisonSheet))
