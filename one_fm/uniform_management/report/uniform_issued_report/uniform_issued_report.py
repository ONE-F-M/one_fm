# Copyright (c) 2013, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.utils import today, getdate, month_diff

def execute(filters=None):
	filters = frappe._dict(filters or {})
	columns, data = get_columns(), get_data(filters)
	return columns, data

def get_columns():
    return [
		_("Employee") + ":Link/Employee:120",
		_("Employee ID") + ":Data:120",
		_("Employee Name") + ":Data:180",
		_("Item") + ":Data:120",
		_("Issued") + ":Date:90",
		_("Issued Qty") + ":Data:90",
		_("Returned Qty") + ":Data:100",
		_("Expire On") + ":Date:90",
		_("Status") + ":Data:80",
		_("Cost") + ":Currency:70",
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
			Uniform.employee, Uniform.employee_id, Uniform.employee_name, Item.item, Item.issued_on,
			Item.quantity, Item.returned, Item.rate, Item.expire_on,
		)
		.where(Uniform.type == "Issue")
	)

	if filters.employee:
		query = query.where(Uniform.employee == filters.employee)

	uniform_list = query.run(as_dict=True)
	for uniform in uniform_list:
		pay_back = calculate_amount_pay_back(uniform, filters.returned_on)
		uniform_status = "Valid"
		if getdate(uniform.expire_on) <= getdate(filters.returned_on):
			uniform_status = "Expired"
		row = [uniform.employee, uniform.employee_id, uniform.employee_name, uniform.item, uniform.issued_on,
			uniform.quantity, uniform.returned, uniform.expire_on, uniform_status, pay_back]
		data.append(row)

	return data

def calculate_amount_pay_back(uniform, returned_on=None):
	pay_back = 0
	if not returned_on:
		returned_on = getdate(today())

	qty_return = uniform.quantity - (uniform.returned or 0)
	if qty_return > 0 and getdate(uniform.expire_on) > getdate(returned_on):
		per_month_rate = (qty_return * uniform.rate) / month_diff(uniform.expire_on, uniform.issued_on)
		pay_back += per_month_rate * month_diff(uniform.expire_on, returned_on)
	return pay_back
