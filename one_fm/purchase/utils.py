# -*- coding: utf-8 -*-
# encoding: utf-8
from __future__ import unicode_literals
import frappe
from frappe import _
import frappe, os
from one_fm.purchase.doctype.request_for_purchase.request_for_purchase  import get_users_with_role
import json
from frappe.model.document import Document
from frappe.utils import get_site_base_path
from erpnext.setup.doctype.employee.employee import get_holiday_list_for_employee
from frappe.utils.data import flt, nowdate, getdate, cint
from frappe.utils.csvutils import read_csv_content
from frappe.utils import cint, cstr, flt, nowdate, comma_and, date_diff, getdate, formatdate ,get_url, get_datetime
from datetime import tzinfo, timedelta, datetime
from dateutil import parser
from datetime import date
from frappe.model.naming import set_name_by_naming_series
from hrms.hr.doctype.leave_ledger_entry.leave_ledger_entry import expire_allocation, create_leave_ledger_entry
from dateutil.relativedelta import relativedelta
from frappe.utils import cint, cstr, date_diff, flt, formatdate, getdate, get_link_to_form, \
    comma_or, get_fullname, add_years, add_months, add_days, nowdate,get_first_day,get_last_day, today
import time
import math, random
import hashlib
from one_fm.api.notification import create_notification_log
from one_fm.utils import (workflow_approve_reject, send_workflow_action_email)
from one_fm.api.doc_events import get_employee_user_id

from frappe.desk.form.assign_to import  remove as remove_assignment
@frappe.whitelist()
def get_warehouse_contact_details(warehouse):
    from frappe.contacts.doctype.contact.contact import get_default_contact, get_contact_details
    contact = get_default_contact('Warehouse', warehouse)
    warehouse = frappe.get_doc('Warehouse', warehouse)
    location = ''
    contact_details = False
    if warehouse.address_line_1:
        location += warehouse.address_line_1+'\n'
    if warehouse.address_line_2:
        location += warehouse.address_line_2+'\n'
    if warehouse.city:
        location += warehouse.city+'\n'
    if warehouse.state:
        location += warehouse.state
    if contact:
        contact_details = get_contact_details(contact)
    return contact_details, location

def get_users_with_role(role):
    """
    Get the users with the role

    Args:
        role: Valid role
    """
    enabled_users = frappe.get_all("User",{'enabled':1})
    enabled_users_ = [i.name for i in enabled_users if i.name!="Administrator"]
    required_users = frappe.get_all("Has Role",{'role':role,'parent':['In',enabled_users_]},['parent'])
    if required_users:
        return [i.parent for i in required_users]
    return []


@frappe.whitelist()
def make_material_delivery_note(source_name, target_doc=None):
    from frappe.model.mapper import get_mapped_doc
    doclist = get_mapped_doc("Purchase Receipt", source_name, 	{
        "Purchase Receipt": {
            "doctype": "Material Delivery Note",
            "field_map": [
                ["name", "purchase_receipt"]
            ],
            "validation": {
                "docstatus": ["=", 1]
            }
        },
        "Purchase Receipt Item": {
            "doctype": "Material Delivery Note Item"
        }
    }, target_doc)

    po = False
    pr = frappe.get_doc('Purchase Receipt', doclist.purchase_receipt)
    for item in pr.items:
        if item.purchase_order:
            po = item.purchase_order
    if po:
        rfp = frappe.get_value('Purchase Order', po, 'one_fm_request_for_purchase')
        if rfp:
            rfm = frappe.get_value('Request for Purchase', rfp, 'request_for_material')
            doclist.request_for_material = rfm if rfm else ''
    return doclist

@frappe.whitelist()
def get_payment_details_for_po(po: str):
    frappe.has_permission('Purchase Order', 'read', po, throw=True)
    mode_of_payment = False
    payment_amount = False
    purchase_order = frappe.get_doc('Purchase Order', po)
    payment = 'In Advance'
    Item = frappe.qb.DocType('Purchase Receipt Item')
    Receipt = frappe.qb.DocType('Purchase Receipt')
    received = (
        frappe.qb.from_(Item)
        .inner_join(Receipt).on(Receipt.name == Item.parent)
        .select(Item.name)
        .where(Receipt.docstatus == 1)
        .where(Item.purchase_order == po)
        .limit(1)
    ).run()
    if received:
        payment = 'On Delivery'
    if purchase_order.payment_schedule:
        for schedule in purchase_order.payment_schedule:
            if schedule.one_fm_payment == payment:
                mode_of_payment = schedule.mode_of_payment
                payment_amount = schedule.payment_amount
    return {'mode_of_payment':mode_of_payment, 'payment_amount':payment_amount}

@frappe.whitelist()
def get_supplier_list(doctype: str, txt: str, searchfield: str, start: int, page_len: int, filters: dict):
    frappe.has_permission('Quotation From Supplier', 'read', throw=True)
    pattern = f"%{txt}%"
    if filters.get('request_for_quotation'):
        Quotation = frappe.qb.DocType('Request for Supplier Quotation')
        Row = frappe.qb.DocType('Request for Supplier Quotation Supplier')
        return (
            frappe.qb.from_(Quotation)
            .inner_join(Row).on(Row.parent == Quotation.name)
            .select(Row.supplier)
            .where(Quotation.name == filters.get('request_for_quotation'))
            .where(Row.supplier.like(pattern))
        ).run()
    Supplier = frappe.qb.DocType('Supplier')
    return frappe.qb.from_(Supplier).select(Supplier.name).where(Supplier.name.like(pattern)).run()


def set_purchase_type_from_rfp(doc, method):
    if doc.one_fm_request_for_purchase:
        doc.purchase_type = frappe.db.get_value("Request for Purchase", doc.one_fm_request_for_purchase, "type")


def validate_store_keeper_project_supervisor(doc, method):
    user = frappe.session.user
    user_emp = frappe.db.get_value("Employee", {"user_id": user}, "name")
    roles_check = "Warehouse Supervisor" in frappe.get_roles()
    if doc.set_warehouse:
        warehouse_manager = frappe.db.get_value("Warehouse", doc.set_warehouse, "one_fm_store_keeper")
        if warehouse_manager:
            emp = frappe.db.get_value("Employee", warehouse_manager, "name")
            if not emp == user_emp:
                frappe.throw("You are not authorized to generate the receipt !")
            else:
                return

    if doc.project:
        project_manager = frappe.db.get_value("Project", doc.project, "project_manager")
        if project_manager:
            if not project_manager == user_emp:
                frappe.throw("You are not authorized to generate this receipt !")
            else:
                return

    if not roles_check:
        frappe.throw("You are not authorized to generate this receipt !")
    else:
        return
