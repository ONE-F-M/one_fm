from unittest.mock import MagicMock

import frappe
from frappe.query_builder import DocType
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides.purchase_order import make_purchase_receipt, set_missing_values


class TestMakePurchaseReceiptFromPurchaseOrder(FrappeTestCase):
	"""Create > Purchase Receipt on a Purchase Order must hand back an unsaved receipt.

	Saving it inside the mapper ran the Purchase Receipt validate hooks before the receiver
	could pick a batch, so a batch tracked item failed with
	"Supplier batch number and Manufacturing/Expiry date - mandatory" (HD 1995438).
	"""

	def test_set_missing_values_does_not_save_the_receipt(self):
		source = frappe._dict(one_fm_request_for_purchase=None, request_for_material=None)
		target = MagicMock()

		set_missing_values(source, target)

		target.save.assert_not_called()
		target.insert.assert_not_called()
		target.run_method.assert_any_call("set_missing_values")
		target.run_method.assert_any_call("calculate_taxes_and_totals")

	def test_open_purchase_order_maps_to_unsaved_receipt(self):
		purchase_order_name = self._get_open_purchase_order(batch_only=True) or self._get_open_purchase_order()
		if not purchase_order_name:
			self.skipTest("No submitted Purchase Order with an unreceived item on this site")

		receipts_before = frappe.db.count("Purchase Receipt")

		purchase_receipt = make_purchase_receipt(purchase_order_name)

		self.assertTrue(purchase_receipt.is_new())
		self.assertEqual(frappe.db.count("Purchase Receipt"), receipts_before)
		self.assertTrue(any(d.purchase_order == purchase_order_name for d in purchase_receipt.items))

	def _get_open_purchase_order(self, batch_only=False):
		PurchaseOrder = DocType("Purchase Order")
		PurchaseOrderItem = DocType("Purchase Order Item")
		Item = DocType("Item")
		query = (
			frappe.qb.from_(PurchaseOrderItem)
			.join(PurchaseOrder)
			.on(PurchaseOrder.name == PurchaseOrderItem.parent)
			.join(Item)
			.on(Item.name == PurchaseOrderItem.item_code)
			.select(PurchaseOrder.name)
			.where(PurchaseOrder.docstatus == 1)
			.where(PurchaseOrder.status.isin(["To Receive and Bill", "To Receive"]))
			.where(PurchaseOrderItem.received_qty < PurchaseOrderItem.qty)
			.where(PurchaseOrderItem.delivered_by_supplier == 0)
			.limit(1)
		)
		if batch_only:
			query = query.where(Item.has_batch_no == 1)
		rows = query.run(pluck=True)
		return rows[0] if rows else None
