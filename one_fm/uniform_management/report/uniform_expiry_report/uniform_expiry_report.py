# Copyright (c) 2024, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.utils import today, getdate, month_diff, date_diff

def execute(filters=None):
	filters = frappe._dict(filters or {})
	columns, data = get_columns(), get_data(filters)
	return columns, data

def get_columns():
    return [
		_("Employee ID") + ":Data:130",
		_("Employee Name") + ":Data:180",
		_("Employee Status") + ":Data:140",
		_("Designation") + ":Link/Designation:120",
		_("Item Code") + ":Link/Item:180",
		_("Item Name") + ":Data:180",
		_("Issued On") + ":Date:130",
		_("Warehouse") + ":Link/Warehouse:120",
		_("Expire On") + ":Date:120",
		_("Days Left for Expiry") + ":Data:180",
		_("Issued Qty") + ":Data:120",
		_("Returned Qty") + ":Data:120"
	]

def get_data(filters):
	data=[]
	conditions = []

	Uniform = frappe.qb.DocType("Employee Uniform")
	Item = frappe.qb.DocType("Employee Uniform Item")
	query = (
		frappe.qb.from_(Uniform)
		.inner_join(Item).on(Uniform.name == Item.parent)
		.select(
			Uniform.employee, Uniform.employee_id, Uniform.employee_name, Item.item, Item.item_name,
			Item.issued_on, Item.quantity, Item.returned, Item.rate, Item.expire_on, Uniform.designation,
			Uniform.warehouse,
		)
		.where(Uniform.type == "Issue")
		.where(Uniform.docstatus == 1)
		.where(Item.quantity > Item.returned)
	)

	if filters.employee:
		query = query.where(Uniform.employee == filters.employee)

	if filters.issued_before:
		query = query.where(Uniform.issued_on <= filters.issued_before)

	uniform_list = query.run(as_dict=True)
	for uniform in uniform_list:
		employee_status = frappe.db.get_value("Employee", uniform.employee, "status")
		days_left_for_expiry = date_diff(uniform.expire_on, getdate())
		row = [
			uniform.employee_id, uniform.employee_name, employee_status, uniform.designation, uniform.item, uniform.item_name,
			uniform.issued_on, uniform.warehouse, uniform.expire_on, days_left_for_expiry, uniform.quantity, uniform.returned
		]
		data.append(row)

	return data
