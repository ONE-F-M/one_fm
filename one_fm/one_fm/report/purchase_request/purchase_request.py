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
        _("Request for Purchase") + ":Link/Request for Purchase:150",
        _("Request for Quotation") + ":Link/Request for Quotation:150",
        _("Requested By") + ":Link/Employee:150",
        _("Requester Name") + "::200",
        _("Purchase Date") + ":Date:150",
        _("Project") + ":Link/Project:150",
        _("Ordered") + "::100",
        _("Status") + "::250"
        ]




def get_data(filters):
    data=[]
    Record = frappe.qb.DocType("Purchase Request")
    query = frappe.qb.from_(Record).select(
        Record.name, Record.request_for_quotation, Record.requested_by, Record.requester_name, Record.purchase_date, Record.code, Record.ordered, Record.docstatus, Record.workflow_state
    )
    doc_status = {"Pending": 0, "Submitted": 1, "Rejected": 2}
    if filters.get("docstatus"):
        query = query.where(Record.docstatus == doc_status[filters.get("docstatus")])
    if filters.get("requested_by"):
        query = query.where(Record.requested_by == filters.get("requested_by"))
    if filters.get("project"):
        query = query.where(Record.code == filters.get("project"))
    if filters.get("from_date"):
        query = query.where(Record.purchase_date >= filters.get("from_date"))
    if filters.get("to_date"):
        query = query.where(Record.purchase_date <= filters.get("to_date"))
    li_list = query.run(as_dict=True)
    pending_state = ''

    for purchase in li_list:

        if purchase.workflow_state=='Pending':
            pending_state = 'Waiting for Finance approval'
        elif purchase.workflow_state=='Approved by Financial':
            pending_state = 'Waiting for Managment approval'

        row = [
            purchase.name,
            purchase.request_for_quotation,
            purchase.requested_by,
            purchase.requester_name,
            purchase.purchase_date,
            purchase.code,
            'Yes' if purchase.ordered==1 else 'No',
            pending_state if purchase.docstatus==0 else 'Submitted' if purchase.docstatus==1 else 'Rejected'
        ]
        data.append(row)

    return data
