# -*- coding: utf-8 -*-
# Copyright (c) 2019, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from frappe.query_builder.functions import Locate
from pypika import Case
from frappe.utils import cint, cstr, flt, nowdate, comma_and, date_diff, getdate, formatdate ,get_url

class ItemRequest(Document):
    def validate(self):
        if hasattr(self,"workflow_state"):
            if "Rejected" in self.workflow_state:
                self.docstatus = 1
                self.docstatus = 2

        page_link = get_url(self.get_url())

        # self.send_notifications(page_link)

        # Line manager
        if frappe.session.user!='Administrator':
            frappe.publish_realtime(event='msgprint', message='New Item Request has been created, need your action <a href="{0}">Here</a>.'.format(page_link), user='Administrator')


    def on_submit(self):
        frappe.msgprint("Your request has been received")

        check_stock = frappe.get_doc({
            "doctype": "Stock Check",
            "item_request": self.name,
            "employee": self.employee,
            "employee_name": self.employee_name,
            "project": self.project,
            "site": self.site,
            "item_request_date": self.posting_date,
            "priority": self.priority,
            "nature_of_demand": self.nature_of_demand,
            "budgeted": self.budgeted
            })

        for item in self.items:
            if item.accepted:
                check_stock.append('item_coding', {"item_code_name":item.item_name,"item_category":item.item_category,"item_description":item.item_description,"qty":item.qty,"uom":item.uom})

        check_stock.flags.ignore_validate = True
        check_stock.flags.ignore_mandatory = True
        check_stock.save()
        frappe.db.commit()

        page_link = get_url(check_stock.get_url())

        # self.send_notifications(page_link)

        # stock manager
        frappe.publish_realtime(event='msgprint', message='New Item Request has been approved, please check next step from <a href="{0}">Here</a> for your Action'.format(page_link), user='Administrator')

        # employee who create
        prefered_email_employee = frappe.get_value("Employee", filters = {"name": self.employee}, fieldname = "prefered_email")
        frappe.publish_realtime(event='msgprint', message='Your Item Request has been approved, and its now under stock review', user=prefered_email_employee)


    def send_notifications(self,page_link):
        from frappe.core.doctype.communication.email import make

        msg_emp = frappe.render_template('one_fm/templates/emails/item_request_emp.html', context={"page_link": page_link})
        msg_mng = frappe.render_template('one_fm/templates/emails/item_request_mng.html', context={"page_link": page_link})

        # sender = frappe.get_value("Email Account", filters = {"default_outgoing": 1}, fieldname = "email_id") or None
        sender = "develop@one-fm.com" or None
        prefered_email_employee = frappe.get_value("Employee", filters = {"name": self.employee}, fieldname = "prefered_email")
        prefered_email_manager = frappe.get_value("Employee", filters = {"name": frappe.session.user}, fieldname = "prefered_email")

        # stock manager
        frappe.publish_realtime(event='msgprint', message='New Item Request has been approved, please check next step from <a href="{0}">Here</a> for your Action'.format(page_link), user='develop@one-fm.com')

        # employee who create
        frappe.publish_realtime(event='msgprint', message='Your Item Request has been approved, and its now under stock review', user=prefered_email_employee)

        if sender and prefered_email_employee:
            try:
                make(subject = "Item Request | {0}".format(self.name), content=msg_mng, recipients=prefered_email_employee,
                    send_email=True, sender=sender)

                print('send email for '+prefered_email_employee)
            except:
                print('could not send for '+prefered_email_employee)

        if sender and  prefered_email_manager:
            try:
                make(subject = "Item Request | {0}".format(page_link), content=msg_mng, recipients=prefered_email_manager,
                    send_email=True, sender=sender)

                print('send email for '+prefered_email_manager)
            except:
                print('could not send for '+prefered_email_manager)




@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_data(doctype: str, txt: str, searchfield: str, start: int, page_len: int, filters: dict):
    frappe.has_permission("Item Request", "read", throw=True)
    Site = frappe.qb.DocType("Project Sites")
    matches = (Site.docstatus < 2) & Site[searchfield].like(f"{txt}%")
    return search_project_sites(filters.get("project_parent"), matches, txt, start, page_len)


def search_project_sites(project, matches, txt, start, page_len):
    """Sites of a project, those matching txt earliest first."""
    Site = frappe.qb.DocType("Project Sites")
    position = Locate(txt.replace("%", ""), Site.site)
    return (
        frappe.qb.from_(Site)
        .select(Site.site)
        .where(Site.parent == project)
        .where(matches)
        .orderby(Case().when(position > 0, position).else_(99999))
        .orderby(Site.idx, order=frappe.qb.desc)
        .orderby(Site.site)
        .limit(page_len)
        .offset(start)
    ).run()
