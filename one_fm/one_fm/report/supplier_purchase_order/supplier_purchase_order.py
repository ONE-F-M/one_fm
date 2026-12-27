# encoding: utf-8
# Copyright (c) 2013, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt
from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.utils import formatdate, getdate, flt, add_days
from datetime import datetime
import datetime
# import operator
import re
from datetime import date
from dateutil.relativedelta import relativedelta


def execute(filters=None):
    columns, data = get_columns(filters), get_data(filters)
    return columns, data

def get_columns(filters):
    return [
        _("Supplier Purchase Order") + ":Link/Supplier Purchase Order:150",
        _("Purchase Request") + ":Link/Purchase Request:150",
        _("Requested By") + ":Link/Employee:150",
        _("Requester Name") + "::200",
        _("Supplier") + ":Link/Supplier:150",
        _("Supplier Name") + "::150",
        _("Place Of Delivery") + ":Link/Warehouse:150",
        _("Delivery Date") + ":Date:150",
        _("Project") + ":Link/Project:150",
        _("Status") + "::250"
        ]




def get_data(filters):
    data=[]
    Record = frappe.qb.DocType("Supplier Purchase Order")
    query = frappe.qb.from_(Record).select(
        Record.name, Record.purchase_request, Record.requested_by, Record.requester_name, Record.supplier, Record.supplier_name, Record.place_of_delivery, Record.delivery_date, Record.code, Record.docstatus, Record.workflow_state
    )
    doc_status = {"Pending": 0, "Submitted": 1, "Rejected": 2}
    if filters.get("docstatus"):
        query = query.where(Record.docstatus == doc_status[filters.get("docstatus")])
    if filters.get("requested_by"):
        query = query.where(Record.requested_by == filters.get("requested_by"))
    if filters.get("supplier"):
        query = query.where(Record.supplier == filters.get("supplier"))
    if filters.get("project"):
        query = query.where(Record.code == filters.get("project"))
    if filters.get("from_date"):
        query = query.where(Record.delivery_date >= filters.get("from_date"))
    if filters.get("to_date"):
        query = query.where(Record.delivery_date <= filters.get("to_date"))
    li_list = query.run(as_dict=True)
    pending_state = ''

    for purchase in li_list:

        if purchase.workflow_state=='Pending':
            pending_state = 'Waiting for Finance approval'
        elif purchase.workflow_state=='Approved by Financial':
            pending_state = 'Waiting for Managment approval'

        row = [
            purchase.name,
            purchase.purchase_request,
            purchase.requested_by,
            purchase.requester_name,
            purchase.supplier,
            purchase.supplier_name,
            purchase.place_of_delivery,
            purchase.delivery_date,
            purchase.code,
            pending_state if purchase.docstatus==0 else 'Submitted' if purchase.docstatus==1 else 'Rejected'
        ]

# Approved and send to supplier
# Deliverd
# Closed

        data.append(row)

    return data

