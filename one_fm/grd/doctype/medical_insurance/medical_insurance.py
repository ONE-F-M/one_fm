# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
import frappe.automation.doctype.assignment_rule.assignment_rule
from frappe.model.document import Document
from frappe.utils import getdate, get_year_start
from frappe import _
from datetime import date
from frappe.utils import now_datetime
from one_fm.grd.doctype.residency_payment_request import residency_payment_request
from one_fm.grd.processa import cancel_processes

class MedicalInsurance(Document):
    def before_insert(self):
        self.cancel_existing()
    
    def cancel_existing(self):
        """Cancel  documents for that employee which were created in previous years"""
        year_threshold = getdate(self.date_of_application).year or getdate().year
        first_day_of_year = getdate(f'01-01-{year_threshold}') #Get the first day of the year
        existing_docs = frappe.get_all(self.doctype,{'date_of_application':['<',first_day_of_year],'name':['!=',self.name],'docstatus':0,'employee':self.employee}, pluck='name')
        if existing_docs:
            for one in existing_docs:
                frappe.db.set_value(self.doctype,one,'workflow_state','Cancelled')
            cancel_processes(self.doctype, existing_docs, _("Replaced by a newer Medical Insurance"))
            frappe.db.commit()

    def validate(self):
        self.set_value()

    def set_value(self):
        if not self.grd_supervisor:
            self.grd_supervisor = frappe.db.get_single_value("HR Settings", "default_grd_supervisor")
        if not self.grd_operator:
            self.grd_operator = frappe.db.get_single_value("HR Settings", "default_grd_operator")



@frappe.whitelist()
def get_employee_data_from_civil_id(civil_id):
    employee_id = frappe.db.exists('Employee', {'one_fm_civil_id': civil_id})
    if employee_id:
        return frappe.get_doc('Employee', employee_id)
