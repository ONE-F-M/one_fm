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
        _("Request for Supplier Quotation") + ":Link/Request for Supplier Quotation:150",
        _("Request for Material") + ":Link/Request for Material:150",
        _("Request for Purchase") + ":Link/Request for Purchase:150",
        _("Transaction Date") + ":Date:150",
        _("Status") + "::250"
        ]




def get_data(filters):
    data=[]
    Record = frappe.qb.DocType("Request for Supplier Quotation")
    query = frappe.qb.from_(Record).select(
        Record.name, Record.request_for_material, Record.request_for_purchase, Record.transaction_date, Record.docstatus, Record.workflow_state
    )
    doc_status = {"Pending": 0, "Submitted": 1, "Rejected": 2}
    if filters.get("docstatus"):
        query = query.where(Record.docstatus == doc_status[filters.get("docstatus")])
    if filters.get("from_date"):
        query = query.where(Record.transaction_date >= filters.get("from_date"))
    if filters.get("to_date"):
        query = query.where(Record.transaction_date <= filters.get("to_date"))
    li_list = query.run(as_dict=True)
    pending_state = ''

    for purchase in li_list:

        if purchase.workflow_state=='Pending':
            pending_state = 'Waiting for Finance approval'
        elif purchase.workflow_state=='Approved by Financial':
            pending_state = 'Waiting for Managment approval'

        row = [
            purchase.name,
            purchase.request_for_material,
            purchase.request_for_purchase,
            purchase.transaction_date,
            pending_state if purchase.docstatus==0 else 'Submitted' if purchase.docstatus==1 else 'Rejected'
        ]
        data.append(row)

    return data
