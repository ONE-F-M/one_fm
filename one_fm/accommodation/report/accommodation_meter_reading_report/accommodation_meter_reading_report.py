# Copyright (c) 2013, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _

def execute(filters=None):
	columns, data = get_columns(), get_data(filters)
	return columns, data

def get_columns():
    return [
        _("Accommodation") + ":Link/Accommodation:120",
		_("Unit") + ":Link/Accommodation Unit:80",
		_("Meter Type") + ":Data:120",
		_("Meter Reference") + ":Data:120",
		_("Reading Date") + ":Date:120",
		_("Reading") + ":Float:120",
		_("Consumption") + ":Float:120"
    ]


def get_data(filters):
	data=[]
	reading_list = get_readings(filters)
	for reading in reading_list:
		row = [
			reading.accommodation,
			reading.accommodation_unit,
			reading.meter_type,
			reading.meter_reference,
			reading.reading_date,
			reading.current_reading,
			reading.consumption
		]
		data.append(row)

	return data

def get_readings(filters):
	Reading = frappe.qb.DocType("Accommodation Meter Reading Record")
	query = frappe.qb.from_(Reading).select("*").where(Reading.docstatus == 1)
	if filters.get("accommodation"):
		query = query.where(Reading.accommodation == filters.get("accommodation"))
	elif filters.get("accommodation_unit"):
		query = query.where(Reading.accommodation_unit == filters.get("accommodation_unit"))
	if filters.get("start_date") and filters.get("to_date"):
		query = query.where(Reading.reading_date.between(filters.get("start_date"), filters.get("to_date")))
	return query.run(as_dict=True)
