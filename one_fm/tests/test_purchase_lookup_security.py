"""Purchase lookups: same results for users with access, refusal for the rest."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

from one_fm.one_fm.doctype.supplier_purchase_order.supplier_purchase_order import SupplierPurchaseOrder
from one_fm.purchase import utils as purchase_utils
from one_fm.purchase.dashboard import item_dashboard_1
from one_fm.purchase.doctype.item_reservation import item_reservation, tasks
from one_fm.purchase.doctype.request_for_purchase import request_for_purchase
from one_fm.tests.test_api_lookup_security import PREFIX, _seed, _user

BUYER = "lookup-buyer@example.com"
OUTSIDER = "lookup-outsider@example.com"

REWRITTEN = (
	"purchase/utils.py",
	"purchase/dashboard/item_dashboard_1.py",
	"purchase/doctype/request_for_purchase/request_for_purchase.py",
	"purchase/doctype/request_for_material/request_for_material.py",
	"purchase/doctype/item_reservation/item_reservation.py",
	"purchase/doctype/item_reservation/tasks.py",
	"one_fm/doctype/supplier_purchase_order/supplier_purchase_order.py",
)


class TestPurchaseLookupSecurity(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		_user(BUYER, ["Employee", "Purchase User", "Warehouse Maintainer"])
		_user(OUTSIDER, ["Employee"])

		cls.item = _seed("Item", "Item", item_code=f"{PREFIX} Item", item_name="Lookup item")
		cls.rfm = _seed("Request for Material", "RFM", docstatus=1, purpose="Purchase", type="Individual")
		cls.rfm_item = _seed(
			"Request for Material Item",
			"RFM Row",
			parent=cls.rfm,
			parenttype="Request for Material",
			parentfield="items",
			item_code=cls.item,
			item_name="Lookup item",
			qty=20,
			stock_qty=20,
		)
		cls.rfp = _seed(
			"Request for Purchase",
			"RFP",
			docstatus=1,
			request_for_material=cls.rfm,
			workflow_state="Approved",
		)
		_seed(
			"Request for Purchase Item",
			"RFP Row",
			parent=cls.rfp,
			parenttype="Request for Purchase",
			parentfield="items",
			qty=10,
		)
		for name, stock_qty, qty, factor in (("Converted", 0, 3, 2), ("Stocked", 5, 1, 1)):
			_seed(
				"Request for Purchase Quotation Item",
				name,
				parent=cls.rfp,
				parenttype="Request for Purchase",
				parentfield="items_to_order",
				request_for_material_item=cls.rfm_item,
				stock_qty=stock_qty,
				qty=qty,
				uom="Box",
				stock_uom="Nos",
				conversion_factor=factor,
			)

		cls.po = cls._order("Latest", "Lookup New Supplier", days=0, rate=7, qty=4, linked=True)
		cls._order("Older", "Lookup Old Supplier", days=-30, rate=5, qty=1, linked=False)
		for name, moment, mode, amount in (
			("Advance", "In Advance", "Cash", 10),
			("Delivery", "On Delivery", "Cheque", 20),
		):
			_seed(
				"Payment Schedule",
				name,
				parent=cls.po,
				parenttype="Purchase Order",
				parentfield="payment_schedule",
				one_fm_payment=moment,
				mode_of_payment=mode,
				payment_amount=amount,
			)

		cls.receipt = _seed("Purchase Receipt", "Receipt", docstatus=1, custom_request_for_material=cls.rfm)
		_seed(
			"Purchase Receipt Item",
			"Receipt Row",
			parent=cls.receipt,
			parenttype="Purchase Receipt",
			parentfield="items",
			purchase_order=cls.po,
			qty=3,
		)
		cls.invoice = _seed("Purchase Invoice", "Invoice", docstatus=0)
		_seed(
			"Purchase Invoice Item",
			"Invoice Row",
			parent=cls.invoice,
			parenttype="Purchase Invoice",
			parentfield="items",
			purchase_receipt=cls.receipt,
		)

		cls.quotation_request = _seed("Request for Supplier Quotation", "RFQ")
		_seed(
			"Request for Supplier Quotation Supplier",
			"RFQ Row",
			parent=cls.quotation_request,
			parenttype="Request for Supplier Quotation",
			supplier=f"{PREFIX} Quoted",
		)
		cls.supplier = _seed("Supplier", "Supplier", supplier_name=f"{PREFIX} Supplier")

	@classmethod
	def _order(cls, name, supplier, days, rate, qty, linked):
		order = _seed(
			"Purchase Order",
			name,
			docstatus=1,
			supplier=supplier,
			transaction_date=add_days(today(), days),
			one_fm_request_for_purchase=cls.rfp if linked else None,
			request_for_material=cls.rfm if linked else None,
		)
		_seed(
			"Purchase Order Item",
			f"{name} Row",
			parent=order,
			parenttype="Purchase Order",
			parentfield="items",
			docstatus=1,
			item_code=cls.item,
			material_request=cls.rfm if linked else None,
			material_request_item=cls.rfm_item if linked else None,
			qty=qty,
			rate=rate,
		)
		return order

	def test_payment_details_follow_the_receipt(self):
		with self.set_user(BUYER):
			self.assertEqual(
				purchase_utils.get_payment_details_for_po(self.po),
				{"mode_of_payment": "Cheque", "payment_amount": 20},
			)

	def test_supplier_list(self):
		args = ("Supplier", PREFIX, "name", 0, 20)
		with self.set_user(BUYER):
			quoted = purchase_utils.get_supplier_list(*args, {"request_for_quotation": self.quotation_request})
			every = purchase_utils.get_supplier_list(*args, {})
		self.assertEqual([row[0] for row in quoted], [f"{PREFIX} Quoted"])
		self.assertIn(self.supplier, [row[0] for row in every])

	def test_item_dashboard_follows_the_purchase_chain(self):
		with self.set_user(BUYER):
			(row,) = item_dashboard_1.get_data(rfm=self.rfm)
		self.assertEqual(
			[row[key] for key in ("rfp", "po", "pr", "pi", "progress")],
			[self.rfp, self.po, self.receipt, self.invoice, 100],
		)

	def test_item_dashboard_filters_by_request_for_purchase(self):
		with self.set_user(BUYER):
			self.assertEqual(item_dashboard_1.get_data(rfp=self.rfp), item_dashboard_1.get_data(rfm=self.rfm))
			self.assertEqual(item_dashboard_1.get_data(rfp="No Such Request"), [])

	def test_last_purchase_is_the_newest_order(self):
		with self.set_user(BUYER):
			details = request_for_purchase.get_last_purchase_details(frappe.as_json([self.item]))
		self.assertEqual(details, {self.item: {"supplier": "Lookup New Supplier", "rate": 7}})

	def test_item_balance_sums_stock_warehouses(self):
		_seed("Warehouse", "Store", is_group=0)
		_seed("Warehouse", "Group", is_group=1)
		stores = frappe.db.count("Warehouse", {"is_group": 0})
		with (
			patch.object(item_reservation, "get_stock_item_details", return_value={"qty": 1}),
			self.set_user(BUYER),
		):
			self.assertEqual(item_reservation.get_item_balance(self.item), {"total": stores})

	def test_reservable_items(self):
		empty = _seed("Request for Material", "Empty RFM")
		with self.set_user(BUYER):
			listed = item_reservation.get_rfm_items("Request for Material", self.rfm, "name", 0, 20, {})
			everything = item_reservation.get_rfm_items("Request for Material", empty, "name", 0, 20, {})
		self.assertEqual([list(row) for row in listed], [[self.item, "Lookup item"]])
		self.assertIn((self.item, "Lookup item"), [tuple(row) for row in everything])

	def test_lookups_refuse_outsider(self):
		calls = (
			(purchase_utils.get_payment_details_for_po, (self.po,)),
			(purchase_utils.get_supplier_list, ("Supplier", "", "name", 0, 20, {})),
			(item_dashboard_1.get_data, (self.rfm,)),
			(item_reservation.get_item_balance, (self.item,)),
			(item_reservation.get_rfm_items, ("Request for Material", self.rfm, "name", 0, 20, {})),
		)
		with self.set_user(OUTSIDER):
			for method, arguments in calls:
				with self.subTest(method=method.__name__):
					self.assertRaises(frappe.PermissionError, method, *arguments)

	def test_last_purchase_is_hidden_without_order_access(self):
		with self.set_user(OUTSIDER):
			self.assertEqual(request_for_purchase.get_last_purchase_details([self.item]), {})

	def test_draft_receipt_does_not_mean_delivery(self):
		frappe.db.set_value("Purchase Receipt", self.receipt, "docstatus", 0)
		self.addCleanup(frappe.db.set_value, "Purchase Receipt", self.receipt, "docstatus", 1)
		self.assertEqual(purchase_utils.get_payment_details_for_po(self.po)["mode_of_payment"], "Cash")

	def test_drafts_are_not_counted(self):
		frappe.db.savepoint("drafts")
		self.addCleanup(frappe.db.rollback, save_point="drafts")
		for doctype, child, link in (
			("Purchase Order", "Purchase Order Item", "request_for_material"),
			("Purchase Receipt", "Purchase Receipt Item", "custom_request_for_material"),
			("Request for Purchase", "Request for Purchase Item", "request_for_material"),
		):
			parent = _seed(doctype, "Draft", docstatus=0, **{link: self.rfm})
			_seed(child, "Draft Row", parent=parent, parenttype=doctype, parentfield="items", qty=100)
		frappe.db.set_value("Purchase Order", f"{PREFIX} Draft", "one_fm_request_for_purchase", self.rfp)
		frappe.db.set_value(
			"Purchase Order Item",
			f"{PREFIX} Draft Row",
			{"material_request": self.rfm, "material_request_item": self.rfm_item},
		)
		rfm = frappe.get_doc("Request for Material", self.rfm)
		self.assertEqual(rfm._get_total_rfp_quantity(), 10)
		self.assertEqual(rfm._get_total_ordered_quantity(), 4)
		self.assertEqual(rfm._get_total_received_quantity(), 3)
		with patch.object(rfm, "_update_percent_field"):
			rfm.update_purchased_qty()
		self.assertEqual(rfm.items[0].purchased_qty, 4)
		with patch("frappe.db.commit"):
			request_for_purchase.update_rfp_status(self.rfp)
		status = frappe.db.get_value("Request for Purchase", self.rfp, "status")
		self.assertEqual(status, "Partially Ordered")

	def test_reservable_items_check_the_source_document(self):
		script = _seed("Server Script", "Script")
		with self.set_user(BUYER):
			self.assertRaises(
				frappe.PermissionError,
				item_reservation.get_rfm_items,
				"Server Script",
				script,
				"name",
				0,
				20,
				{},
			)

	def test_order_status_counts_submitted_orders(self):
		with patch("frappe.db.commit"):
			request_for_purchase.update_rfp_status(self.rfp)
		self.assertEqual(frappe.db.get_value("Request for Purchase", self.rfp, "status"), "Partially Ordered")

	def test_material_request_pending_quantity(self):
		rfp = frappe.get_doc("Request for Purchase", self.rfp)
		fields = ["custom_rfp_quantity", "custom_pending_quantity"]
		for delete_event, expected in ((False, (11, 9)), (True, (0, 20))):
			with patch.object(request_for_purchase.RequestforPurchase, "validate_rfm_quantity"):
				rfp._update_linked_rfm_quantities(delete_event=delete_event)
			values = frappe.db.get_value("Request for Material Item", self.rfm_item, fields)
			self.assertEqual(values, expected)

	def test_material_request_totals(self):
		rfm = frappe.get_doc("Request for Material", self.rfm)
		self.assertEqual(rfm._get_total_rfp_quantity(), 10)
		self.assertEqual(rfm._get_total_ordered_quantity(), 4)
		self.assertEqual(rfm._get_total_received_quantity(), 3)

	def test_purchased_quantity_from_orders(self):
		rfm = frappe.get_doc("Request for Material", self.rfm)
		with patch.object(rfm, "_update_percent_field"):
			rfm.update_purchased_qty()
		self.assertEqual(rfm.items[0].purchased_qty, 4)

	def test_transfer_request_gets_purchased_quantity(self):
		source = _seed("Request for Material", "Transfer", purpose="Transfer")
		source_item = self._material_row("Transfer Row", source, 25)
		purchase = _seed(
			"Request for Material",
			"Linked Purchase",
			docstatus=1,
			purpose="Purchase",
			workflow_state="Approved",
			issue_transfer_rfm=source,
		)
		self._material_row("Linked Row", purchase, 8)
		with patch("frappe.db.commit"):
			frappe.get_doc("Request for Material", purchase).set_purchase_rfm_quantity()
		fields = ["purchase_rfm_quantity", "custom_pending_quantity"]
		values = frappe.db.get_value("Request for Material Item", source_item, fields)
		self.assertEqual(values, (8, 17))

	def _material_row(self, name, parent, stock_qty):
		return _seed(
			"Request for Material Item",
			name,
			parent=parent,
			parenttype="Request for Material",
			parentfield="items",
			item_code=self.item,
			stock_qty=stock_qty,
		)

	def test_past_reservations_are_completed(self):
		past = _seed("Item Reservation", "Past", status="Active", to_date=add_days(today(), -1))
		current = _seed("Item Reservation", "Current", status="Active", to_date=today())
		tasks.clear_reservations()
		self.assertEqual(frappe.db.get_value("Item Reservation", past, "status"), "Completed")
		self.assertEqual(frappe.db.get_value("Item Reservation", current, "status"), "Active")

	def test_overlapping_reservation_is_refused(self):
		_seed(
			"Item Reservation",
			"Booked",
			item_code=self.item,
			docstatus=1,
			status="Active",
			from_date=add_days(today(), 10),
			to_date=add_days(today(), 20),
		)
		draft = frappe.new_doc("Item Reservation")
		draft.item_code = self.item
		draft.from_date = add_days(today(), 15)
		draft.to_date = add_days(today(), 30)
		self.assertRaises(frappe.ValidationError, draft.validate_reservation_date)
		# only the end date falls inside the booking
		draft.from_date = add_days(today(), 5)
		draft.to_date = add_days(today(), 15)
		self.assertRaises(frappe.ValidationError, draft.validate_reservation_date)
		draft.item_code = 'x" OR "1"="1'
		draft.validate_reservation_date()

	def test_already_purchased_item_names_its_own_order(self):
		selected = _seed("Purchase Request Item", "Selected", selected=1)
		_seed(
			"Supplier Purchase Order Item",
			"Bought",
			parent=f"{PREFIX} SPO",
			parenttype="Supplier Purchase Order",
			item_code=self.item,
		)
		for item_code, expected in ((self.item, f"{PREFIX} SPO"), ("x' OR '1'='1", "already purchased !")):
			row = SimpleNamespace(item_code=item_code, purchase_request_item_id=selected, qty=1)
			with self.assertRaises(frappe.ValidationError) as refusal:
				SupplierPurchaseOrder.validate_selected_item(SimpleNamespace(items=[row]))
			self.assertIn(expected, str(refusal.exception))

	def test_no_query_text_is_built(self):
		app = Path(frappe.get_app_path("one_fm"))
		for path in REWRITTEN:
			with self.subTest(path=path):
				self.assertNotIn("frappe.db.sql(", app.joinpath(path).read_text())
