# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
import json
from frappe.model.document import Document
from frappe import _
from erpnext.stock.get_item_details import get_item_details
from one_fm.one_fm import processa_rules


class EmployeeUniform(Document):
    def before_insert(self):
        if self.type == 'Return':
            self.naming_series = 'EUR-.YYYY.-'
        else:
            self.naming_series = 'EUI-.YYYY.-'
        if not self.employee and self.employee_id:
            employee = frappe.db.get_value(
                'Employee', {'employee_id': self.employee_id})
            if employee:
                self.employee = employee

    @frappe.whitelist()
    def set_uniform_details(self):
        uniforms = False
        if self.employee:
            if self.type == "Issue" and self.designation:
                uniforms = get_project_uniform_details(self.designation)
                if not uniforms:
                    frappe.msgprint(msg='No Designation Profile - Uniforms Found',
                                    title='Warning',
                                    indicator='red'
                                    )
            elif self.type == "Return":
                uniforms = get_items_to_return(self.employee)

        if uniforms:
            for uniform in uniforms:
                uniform_issue_ret = self.append('uniforms')
                uniform_issue_ret.item = uniform.item
                uniform_issue_ret.item_name = uniform.item_name
                uniform_issue_ret.actual_quantity = uniform.quantity
                uniform_issue_ret.quantity = uniform.quantity
                uniform_issue_ret.uom = uniform.uom
                if self.type == "Issue":
                    args = {
                        'item_code': uniform.item,
                        'doctype': self.doctype,
                        'buying_price_list': frappe.defaults.get_defaults().buying_price_list,
                        'currency': frappe.defaults.get_defaults().currency,
                        'name': self.name,
                        'qty': uniform.quantity,
                        'company': self.company,
                        'conversion_rate': 1,
                        'plc_conversion_rate': 1
                    }
                    uniform_issue_ret.rate = get_item_details(
                        args).price_list_rate
                    if self.issued_on:
                        uniform_issue_ret.expire_on = frappe.utils.add_months(
                            self.issued_on, 12)
                elif self.type == "Return":
                    uniform_issue_ret.expire_on = uniform.expire_on
                    uniform_issue_ret.rate = uniform.rate
                    uniform_issue_ret.issued_item_link = uniform.issued_item_link
                    uniform_issue_ret.issued_on = uniform.issued_on


def get_project_uniform_details(designation_id, project_id=''):
    if frappe.db.get_value('Designation', designation_id, 'one_fm_is_uniform_needed_for_this_job'):
        filters = {'designation': designation_id, 'project': project_id}
        query = """
			select
				name
			from
				`tabDesignation Profile`
			where
				designation=%(designation)s {condition}
		"""

        condition = "and project IS NULL"
        if project_id:
            condition = "and project=%(project)s"

        profile_id = frappe.db.sql(query.format(
            condition=condition), filters, as_dict=1)
        if not profile_id and project_id:
            condition = "and project IS NULL"
            profile_id = frappe.db.sql(query.format(
                condition=condition), filters, as_dict=1)
        if profile_id and profile_id[0]['name']:
            profile = frappe.get_doc(
                'Designation Profile', profile_id[0]['name'])
            return profile.uniforms if profile.uniforms else False
    return False


def get_items_to_return(employee_id):
    return get_issued_items_not_returned(employee_id)


def get_issued_items_not_returned(employee_id, item=False):
    query = """
		select
			i.item, i.item_name, (i.quantity - i.returned) as quantity, i.uom, i.expire_on, i.rate,
			i.name as issued_item_link, u.issued_on
		from
			`tabEmployee Uniform Item` i, `tabEmployee Uniform` u
		where
			i.parent=u.name and u.employee = %(employee)s and i.returned < i.quantity and u.type = 'Issue'
			and u.docstatus = 1
	"""
    if item:
        query += " and %(item)s"
    return frappe.db.sql(query, {'employee': employee_id, 'item': item}, as_dict=True)


@frappe.whitelist()
def issued_items_not_returned(doctype, txt, searchfield, start, page_len, filters):
    query = """
		select
			i.item, i.item_name
		from
			`tabEmployee Uniform Item` i, `tabEmployee Uniform` u
		where
			i.parent=u.name and u.employee = %(employee)s and i.returned < i.quantity and u.type = 'Issue'
			and u.docstatus = 1 and (i.item like %(txt)s or i.item_name like %(txt)s)
			limit %(start)s, %(page_len)s"""
    return frappe.db.sql(query,
                         {
                             'employee': filters.get("employee"),
                             'start': start,
                             'page_len': page_len,
                             'txt': "%%%s%%" % txt
                         }
                         )


@frappe.whitelist()
def get_item_types(items):
    if not items:
        return []

    if isinstance(items, str):
        items = json.loads(items)

    item_types = frappe.get_all(
        "Item",
        filters={"name": ("in", items)},
        fields=["item_type"]
    )

    return [item.get("item_type") for item in item_types if item.get("item_type")]


@frappe.whitelist()
def create_quality_feedbacks(employee_uniform: str, selected_feedbacks: str | list | None = None):
    """
    Create Quality Feedback documents for each selected feedback row (item + template).
    The rules live in the Server Script "Quality Feedback - Create Schedule"; the owner edits them there.
    selected_feedbacks: list of dicts with keys: item_code, item_name, quantity, version_no, quality_feedback_template, feedback_template_version, etc.
    """
    frappe.get_doc("Employee Uniform", employee_uniform).check_permission("write")

    rules = processa_rules.site_rules("Quality Feedback - Create Schedule")
    if rules is None:
        frappe.throw(_("Server Script Quality Feedback - Create Schedule is missing. Import the Quality Feedback Lifecycle."))

    return rules["create_quality_feedbacks"](employee_uniform, selected_feedbacks)
