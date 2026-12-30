# Copyright (c) 2013, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from pypika import Field

def execute(filters=None):
	columns, data = get_columns(), get_data()
	return columns, data

def get_columns():
    return [
        _("Code/Rer") + ":Link/Request for Material:150",
        _("Department") + ":Data:150",
        _("Type") + ":Data:150",
        _("Requested by") + ":Data:200",
		_("Status") + ":Data:120",
        _("Accepted by") + ":Data:150",
		_("Approved by") + ":Data:150",
        ]

def get_data():
	data=[]
	rfm_list=frappe.qb.from_("Request for Material").select("*").where(Field("docstatus") == 1).run(as_dict=True)

	for rfm in rfm_list:
		accepted = rfm.request_for_material_accepter if rfm.status == 'Accepted' else ''
		approved = ""
		if rfm.status == 'Approved':
			approved = rfm.request_for_material_approver
			accepted = rfm.request_for_material_accepter
		row = [
			rfm.name,
			rfm.department,
			rfm.type,
			rfm.requested_by,
			rfm.status,
			accepted,
			approved
		]
		if rfm.status == "Approved" and not rfm.request_for_material_approver:
			continue
		if rfm.status == "Accepted" and not rfm.request_for_material_accepter:
			continue
		data.append(row)

	return data
