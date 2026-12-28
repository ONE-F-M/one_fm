# Copyright (c) 2013, ONE FM and contributors
# For license information, please see license.txt

import frappe
from erpnext.stock.report.stock_balance.stock_balance import StockBalanceReport
from frappe import _
from frappe.query_builder.functions import Sum


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.from_date:
		frappe.throw(_("'From Date' is required"))
	if not filters.to_date:
		frappe.throw(_("'To Date' is required"))

	if filters.item_code:
		filters.item_code = [filters.item_code]
	filters.include_zero_stock_items = 1
	filters.valuation_field_type = "Currency"
	return ItemReservationStockBalance(filters).run()


class ItemReservationStockBalance(StockBalanceReport):
	"""ERPNext's Stock Balance with Item Reservation quantities and reorder levels."""

	def prepare_new_data(self):
		super().prepare_new_data()
		self.data.sort(key=lambda row: (row.company, row.item_code, row.warehouse))
		self.add_reserved_qty()
		self.add_reorder_levels()

	def add_reserved_qty(self):
		# one row per item carries the quantity, so the total row counts it once
		reserved = get_reserved_qty(self.filters.from_date, self.filters.to_date)
		for row in self.data:
			qty = reserved.pop(row.item_code, None)
			if qty:
				row.reserved_qty = qty

	def add_reorder_levels(self):
		levels = get_reorder_levels(list({row.item_code for row in self.data}))
		for row in self.data:
			level = levels.get((row.item_code, row.warehouse)) or frappe._dict()
			row.reorder_level = level.warehouse_reorder_level or 0
			row.reorder_qty = level.warehouse_reorder_qty or 0

	def get_columns(self):
		columns = [column for column in super().get_columns() if column["fieldname"] != "reserved_stock"]
		position = next(i for i, column in enumerate(columns) if column["fieldname"] == "bal_qty") + 1
		columns.insert(position, get_qty_column(_("Reserved Qty"), "reserved_qty"))
		position = next(i for i, column in enumerate(columns) if column["fieldname"] == "company")
		columns[position:position] = [
			get_qty_column(_("Reorder Level"), "reorder_level"),
			get_qty_column(_("Reorder Qty"), "reorder_qty"),
		]
		return columns


def get_reserved_qty(from_date, to_date):
	"""Reserved quantity per item for reservations starting or ending in the period."""
	Reservation = frappe.qb.DocType("Item Reservation")
	rows = (
		frappe.qb.from_(Reservation)
		.select(Reservation.item_code, Sum(Reservation.qty))
		.where(Reservation.docstatus == 1)
		.where(Reservation.status.isin(["Active", "Completed"]))
		.where(Reservation.from_date[from_date:to_date] | Reservation.to_date[from_date:to_date])
		.groupby(Reservation.item_code)
	).run()
	return dict(rows)


def get_reorder_levels(items):
	if not items:
		return {}
	rows = frappe.get_all(
		"Item Reorder",
		filters={"parent": ["in", items]},
		fields=["parent", "warehouse", "warehouse_reorder_level", "warehouse_reorder_qty"],
	)
	return {(row.parent, row.warehouse): row for row in rows}


def get_qty_column(label, fieldname):
	return {"label": label, "fieldname": fieldname, "fieldtype": "Float", "width": 100, "convertible": "qty"}
