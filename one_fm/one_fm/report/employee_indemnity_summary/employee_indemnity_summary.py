# Copyright (c) 2022, ONE FM and Contributors
# For license information, please see license.txt

import frappe
from frappe import _

def execute(filters=None):
	columns, data = get_columns(), get_data(filters)
	return columns, data

def get_data(filters):
	Indemnity = frappe.qb.DocType("Employee Indemnity")
	query = (
		frappe.qb.from_(Indemnity)
		.select(
			Indemnity.employee, Indemnity.employee_name, Indemnity.department, Indemnity.exit_status,
			Indemnity.indemnity_amount, Indemnity.transaction_date, Indemnity.indemnity_allocation,
			Indemnity.indemnity_policy,
		)
		.where(Indemnity.transaction_date[filters.from_date:filters.to_date])
		.orderby(Indemnity.transaction_date)
	)
	if filters.department:
		query = query.where(Indemnity.department == filters.department)
	if filters.employee:
		query = query.where(Indemnity.employee == filters.employee)
	return query.run(as_dict=True)

def get_columns():
	return [
		{"label": _("Employee"), "fieldname": "employee", "fieldtype": "Link", "options": "Employee", "width": 140},
		{"label": _("Employee Name"), "fieldname": "employee_name", "fieldtype": "Data", "width": 180},
		{"label": _("Amount"), "fieldname": "indemnity_amount", "fieldtype": "Currency", "width": 120},
		{"label": _("Date"), "fieldname": "transaction_date", "fieldtype": "Date", "width": 100},
		{"label": _("Department"), "fieldname": "department", "fieldtype": "Link", "width": 150, "options": "Department"},
		{"label": _("Exist Status"), "fieldname": "exit_status", "fieldtype": "Data", "width": 120},
		{"label": _("Indemnity Allocation"), "fieldname": "indemnity_allocation", "fieldtype": "Link", "width": 150, "options": "Indemnity Allocation"},
		{"label": _("Indemnity Policy"), "fieldname": "indemnity_policy", "fieldtype": "Link", "width": 180, "options": "Indemnity Policy"},
	]
