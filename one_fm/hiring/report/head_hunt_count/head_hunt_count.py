# Copyright (c) 2013, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.query_builder.functions import Count

def execute(filters=None):
	columns, data = get_columns(), get_data(filters)
	return columns, data

def get_columns():
    return [
		_("Head Hunt Doc") + ":Link/Head Hunt:150",
		_("Source") + ":Data:150",
		_("Creation Date") + ":Date:150",
		_("Total Count") + ":Data:150",
        ]


def get_data(filters):
	data=[]
	Head = frappe.qb.DocType("Head Hunt")
	Item = frappe.qb.DocType("Head Hunt Item")
	item_count = (
		frappe.qb.from_(Item)
		.select(Count("*"))
		.where(Item.parenttype == "Head Hunt")
		.where(Item.parent == Head.name)
	)
	query = frappe.qb.from_(Head).select(Head.name, Head.lead_owner, Head.creation, item_count.as_("count"))
	if filters.get("source"):
		query = query.where(Head.lead_owner == filters.get("source"))
	if filters.get("from_date"):
		query = query.where(Head.creation >= filters.get("from_date"))
	if filters.get("to_date"):
		query = query.where(Head.creation <= filters.get("to_date"))
	head_hunt = query.run(as_dict=True)

	for h in head_hunt:
		row = [ h.name, h.lead_owner, h.creation, h.count ]
		data.append(row)
	return data