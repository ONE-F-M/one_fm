# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from one_fm.one_fm.doctype.item_request.item_request import search_project_sites
from frappe.utils import cint, cstr, flt, nowdate, comma_and, date_diff, getdate

class PurchaseRequest(Document):

    def validate(self):
        if hasattr(self,"workflow_state"):
            if "Rejected" in self.workflow_state:
                self.docstatus = 1
                self.docstatus = 2
                

    # def validate(self):
    #     selected_suppliers = []
    #     linked_suppliers = []

    #     for existed_supplier in self.items:
    #         linked_suppliers.append(existed_supplier.supplier)

    #     for supp in self.suppliers_quotation:
    #         if supp.approved:
    #             selected_suppliers.append(supp.supplier)

    #     for supplier in selected_suppliers:
    #         doc = frappe.new_doc("Purchase Order")
    #         doc.supplier = supplier

    #         for i in self.items:
    #             if supplier==i.supplier:
    #                 doc.append("items", {
    #                     "item_code": i.item_code,
    #                     "schedule_date": i.reqd_by_date,
    #                     "description": i.description,
    #                     "qty": float(i.requested_quantity),
    #                     "uom": i.uom,
    #                     "rate": i.unit_price,
    #                     "project": self.code
    #                 })

    #         if supplier in linked_suppliers:
    #             doc.flags.ignore_mandatory = True
    #             doc.insert(ignore_permissions=True)



        # frappe.get_doc({
        #     "doctype": "Project Planning",
        #     "project_name": self.project_name
        # }).save(ignore_permissions = True)

        # frappe.db.commit()

        # pp = frappe.get_value("Project Planning", filters = {"project_name": self.project_name}, fieldname = "name")

        # frappe.msgprint(_("""Project Planning have been created: <b><a href="#Form/Project Planning/{pp}">{pp}</a></b>""".format(pp = pp)))




@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_sites(doctype: str, txt: str, searchfield: str, start: int, page_len: int, filters: dict):
    frappe.has_permission("Purchase Request", "read", throw=True)
    Site = frappe.qb.DocType("Project Sites")
    matches = Site[searchfield].like(f"{txt}%") | Site.site.like(f"{txt}%")
    return search_project_sites(filters.get("project"), matches, txt, start, page_len)

