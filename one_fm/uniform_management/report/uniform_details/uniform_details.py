# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.utils import flt, today
from erpnext.stock.utils import update_included_uom_in_report

def execute(filters=None):
	filters = frappe._dict(filters or {})
	include_uom = filters.get("include_uom")
	columns = get_columns()
	bin_list = get_bin_list(filters)
	item_map = get_item_map(filters.get("item_code"), include_uom)

	warehouse_company = {}
	data = []
	conversion_factors = []
	for bin in bin_list:
		item = item_map.get(bin.item_code)

		if not item:
			# likely an item that has reached its end of life
			continue

		# item = item_map.setdefault(bin.item_code, get_item(bin.item_code))
		company = warehouse_company.setdefault(bin.warehouse,
			frappe.db.get_value("Warehouse", bin.warehouse, "company"))

		if filters.brand and filters.brand != item.brand:
			continue

		elif filters.item_group and filters.item_group != item.item_group:
			continue

		elif filters.company and filters.company != company:
			continue

		re_order_level = re_order_qty = 0

		for d in item.get("reorder_levels"):
			if d.warehouse == bin.warehouse:
				re_order_level = d.warehouse_reorder_level
				re_order_qty = d.warehouse_reorder_qty

		shortage_qty = 0
		if (re_order_level or re_order_qty) and re_order_level > bin.projected_qty:
			shortage_qty = re_order_level - flt(bin.projected_qty)
		distributed = 0
		distribution_list = get_distributions(item.name)
		for distribution in distribution_list:
			distributed += distribution.quantity - distribution.returned
		data.append([item.name, item.description, item.item_group,
			item.stock_uom, bin.actual_qty+distributed, distributed, bin.actual_qty, bin.used_warehouse_qty])

		if include_uom:
			conversion_factors.append(item.conversion_factor)

	update_included_uom_in_report(columns, data, include_uom, conversion_factors)
	return columns, data

def get_columns():
	return [
		{"label": _("Item Code"), "fieldname": "item_code", "fieldtype": "Link", "options": "Item", "width": 120},
		{"label": _("Description"), "fieldname": "description", "width": 400},
		{"label": _("Item Group"), "fieldname": "item_group", "fieldtype": "Link", "options": "Item Group", "width": 100},
		{"label": _("UOM"), "fieldname": "stock_uom", "fieldtype": "Link", "options": "UOM", "width": 70},
		{"label": _("Received"), "fieldname": "received", "fieldtype": "Float", "width": 80, "convertible": "qty"},
		{"label": _("Distributed"), "fieldname": "distributed", "fieldtype": "Float", "width": 90, "convertible": "qty"},
		{"label": _("New Uniform"), "fieldname": "actual_qty", "fieldtype": "Float", "width": 100, "convertible": "qty"},
		{"label": _("Used Uniform"), "fieldname": "planned_qty", "fieldtype": "Float", "width": 110, "convertible": "qty"}
	]

def get_distributions(item_code):
	Item = frappe.qb.DocType("Employee Uniform Item")
	Uniform = frappe.qb.DocType("Employee Uniform")
	return (
		frappe.qb.from_(Item)
		.inner_join(Uniform).on(Item.parent == Uniform.name)
		.select(Item.quantity, Item.returned)
		.where(Uniform.docstatus == 1)
		.where(Uniform.type == "Issue")
		.where(Item.quantity > Item.returned)
		.where(Item.item == item_code)
	).run(as_dict=True)

def get_bin_list(filters):
	Bin = frappe.qb.DocType("Bin")
	query = (
		frappe.qb.from_(Bin)
		.select(
			Bin.item_code, Bin.warehouse, Bin.actual_qty, Bin.planned_qty, Bin.indented_qty, Bin.ordered_qty,
			Bin.reserved_qty, Bin.reserved_qty_for_production, Bin.reserved_qty_for_sub_contract, Bin.projected_qty,
		)
		.orderby(Bin.item_code)
		.orderby(Bin.warehouse)
	)
	if filters.item_code:
		query = query.where(Bin.item_code == filters.item_code)

	if filters.warehouse:
		warehouse_details = frappe.db.get_value("Warehouse", filters.warehouse, ["lft", "rgt"], as_dict=1)

		if warehouse_details:
			Warehouse = frappe.qb.DocType("Warehouse")
			within = (
				frappe.qb.from_(Warehouse)
				.select(Warehouse.name)
				.where(Warehouse.lft >= warehouse_details.lft)
				.where(Warehouse.rgt <= warehouse_details.rgt)
			)
			query = query.where(Bin.warehouse.isin(within))

	bin_list = query.run(as_dict=True)

	used_warehouse_bin_list = get_used_uniform_qty()
	for bin in bin_list:
		if used_warehouse_bin_list:
			for used_bin in used_warehouse_bin_list:
				if used_bin.item_code == bin.item_code:
					bin['used_warehouse_qty'] = used_bin.actual_qty
	return bin_list

def get_used_uniform_qty(item_code=None):
	# TODO:
	return False

def get_item_map(item_code, include_uom):
	"""Optimization: get only the item doc and re_order_levels table"""

	Item = frappe.qb.DocType("Item")
	Bin = frappe.qb.DocType("Bin")
	query = (
		frappe.qb.from_(Item)
		.select(Item.name, Item.item_name, Item.description, Item.item_group, Item.brand, Item.stock_uom)
		.where(Item.is_stock_item == 1)
		.where(Item.disabled == 0)
		.where((Item.end_of_life > today()) | Item.end_of_life.isnull() | (Item.end_of_life == "0000-00-00"))
		.where(Item.name.isin(frappe.qb.from_(Bin).select(Bin.item_code)))
	)
	if include_uom:
		Conversion = frappe.qb.DocType("UOM Conversion Detail")
		query = (
			query.left_join(Conversion)
			.on((Conversion.parent == Item.name) & (Conversion.uom == include_uom))
			.select(Conversion.conversion_factor)
		)
	if item_code:
		query = query.where(Item.item_code == item_code)
	items = query.run(as_dict=True)

	Reorder = frappe.qb.DocType("Item Reorder")
	reorder_query = frappe.qb.from_(Reorder).select("*")
	if item_code:
		reorder_query = reorder_query.where(Reorder.parent == item_code)

	reorder_levels = frappe._dict()
	for ir in reorder_query.run(as_dict=True):
		if ir.parent not in reorder_levels:
			reorder_levels[ir.parent] = []

		reorder_levels[ir.parent].append(ir)

	item_map = frappe._dict()
	for item in items:
		item["reorder_levels"] = reorder_levels.get(item.name) or []
		item_map[item.name] = item

	return item_map
