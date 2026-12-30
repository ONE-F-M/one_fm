# Copyright (c) 2022, ONE FM and contributors
# For license information, please see license.txt

import frappe

from frappe import _

def execute(filters=None):
	return get_columns(), get_data(filters)


def get_data(filters):
	print(filters)
	Report = frappe.qb.DocType("Prepared Report")
	query = (
		frappe.qb.from_(Report)
		.select(Report.name, Report.ref_report_doctype, Report.creation)
		.where(Report.ref_report_doctype == "Roster Projection View")
		.orderby(Report.creation, order=frappe.qb.desc)
	)
	if filters.date:
		query = query.where(
			Report.creation.between(f"{filters.date} 00:00:00.000000", f"{filters.date} 23:59:59.999999")
		)
	data = query.run(as_dict=True)
	for row in data:
		row.name = "<a href='/app/query-report/Roster Projection View/prepared_report_name={row.name}'>{row.name}</a>".format(
			row=row
		)
	return data

def get_columns():
	return [
		{
			'fieldname': 'name',
			'label': _('Data'),
			'fieldtype': 'HTML',
			'width': 120
		},
		{
			'fieldname': 'creation',
			'label': _('Date'),
			'fieldtype': 'Date',
			'width': 200
		}
	]