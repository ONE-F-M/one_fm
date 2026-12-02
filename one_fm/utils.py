# -*- coding: utf-8 -*-
# encoding: utf-8
from __future__ import unicode_literals
import os, json, math, pymysql, requests, datetime
from datetime import date, timedelta, datetime
from dateutil.relativedelta import relativedelta
from datetime import datetime
import pandas as pd
from six import string_types

from firebase_admin import messaging
import frappe
from frappe import _
from frappe.auth import validate_ip_address
from frappe.model.workflow import apply_workflow
from frappe.utils.nestedset import validate_loop
from frappe.query_builder import DocType
from frappe.desk.form.assign_to import add as add_assignment
from frappe.desk.notifications import extract_mentions
from frappe.desk.doctype.notification_log.notification_log import get_title, get_title_html
from frappe.core.doctype.doctype.doctype import validate_series
from frappe.utils.user import get_users_with_role
from frappe.permissions import has_permission
from frappe.model.workflow import apply_workflow
from frappe.desk.form import assign_to
from frappe.desk.query_report import get_report_doc
from frappe.model.naming import make_autoname
from deep_translator import GoogleTranslator
from frappe.utils import (
    cint, cstr, date_diff, flt, formatdate, getdate, get_link_to_form,
    comma_or, get_fullname, add_years, add_months, add_days,
    nowdate,get_first_day,get_last_day, today, now_datetime, rounded, get_url,
    get_datetime, add_to_date, time_diff, get_time, get_url_to_form, strip_html, now
)
from frappe.workflow.doctype.workflow_action.workflow_action import (
    get_email_template, deduplicate_actions, get_next_possible_transitions,
    get_doc_workflow_state, get_workflow_name, get_workflow_action_url, get_confirm_workflow_action_url,
    get_users_next_action_data as _get_users_next_action_data, get_email_template_from_workflow
)

import erpnext
from erpnext.setup.doctype.employee.employee import (
    get_holiday_list_for_employee, get_employee_email
)


from hrms.hr.utils import get_holidays_for_employee
from hrms.hr.doctype.interview_feedback.interview_feedback import get_applicable_interviewers
from hrms.hr.doctype.leave_ledger_entry.leave_ledger_entry import (
    expire_allocation, create_leave_ledger_entry
)

from one_fm.api.notification import create_notification_log, get_employee_user_id

from one_fm.processor import sendemail, is_user_id_company_prefred_email_in_employee
from one_fm.one_fm.payroll_utils import get_user_list_by_role
from one_fm.operations.doctype.operations_shift.operations_shift import get_shift_supervisor
from one_fm.api import api
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow


def get_common_email_args(doc):
	doctype = doc.get("doctype")
	docname = doc.get("name")

	email_template = get_email_template_from_workflow(doc)
	if email_template:
		subject = frappe.render_template(email_template.subject, vars(doc))
		response = frappe.render_template(email_template.response, vars(doc))
	else:
		subject = _("Workflow Action") + f" on {doctype}: {docname}"
		response = get_link_to_form(doctype, docname, f"{doctype}: {docname}")

	common_args = {
		"template": "workflow_action",
		"header": "Workflow Action",
		"attachments": [],
		"subject": subject,
		"message": response,
	}
	return common_args


def send_gp_letter_attachment_reminder2(is_scheduled_event=True):
    """
    Args:
        is_scheduled_event -> Boolean (Default True) If method is triggered from anywhere else than the scheduled event, Pass "False" to avoid email trigger check from "ONEFM General Setting"
    """
    gp_letters_request = frappe.db.sql_list("select DISTINCT gp_letter_request_reference from `tabGP Letter` where (gp_letter_attachment is NULL or gp_letter_attachment='' ) ")

    for gp_letter_request in gp_letters_request:
        gp_letter_doc = frappe.get_doc("GP Letter Request", gp_letter_request)
        if gp_letter_doc.upload_reminder1 and not gp_letter_doc.upload_reminder2:
            after_three_days = add_days(gp_letter_doc.upload_reminder1, 3)

            get_defferent = date_diff(getdate(nowdate()), after_three_days)
            # if get_datetime(frappe.utils.now())>=get_datetime(after_three_days):

            if get_defferent>=0:

                grd_name = frappe.db.get_single_value('GP Letter Request Setting', 'grd_name')
                grd_number = frappe.db.get_single_value('GP Letter Request Setting', 'grd_number')

                msg = frappe.render_template('one_fm/templates/emails/gp_letter_attachment_reminder.html', context={"candidates": gp_letter_doc.gp_letter_candidates, "grd_name": grd_name, "grd_number": grd_number})
                sender = frappe.get_value("Email Account", filters = {"default_outgoing": 1}, fieldname = "email_id") or None
                recipient = frappe.db.get_single_value('GP Letter Request Setting', 'travel_agent_email')
                cc = frappe.db.get_single_value('GP Letter Request Setting', 'grd_email')

                sendemail(sender=sender, recipients= recipient,
                    content=msg, subject="GP Letter Upload Reminder" ,cc=cc, is_scheduler_email=is_scheduled_event)

                gp_letter_doc.upload_reminder2 = frappe.utils.now()
                gp_letter_doc.save(ignore_permissions = True)


def send_gp_letter_attachment_reminder3(is_scheduled_event=True):
    """
    Args:
        is_scheduled_event -> Boolean (Default True) If method is triggered from anywhere else than the scheduled event, Pass "False" to avoid email trigger check from "ONEFM General Setting"
    """
    gp_letters_request = frappe.db.sql_list("select DISTINCT gp_letter_request_reference from `tabGP Letter` where (gp_letter_attachment is NULL or gp_letter_attachment='' ) ")

    for gp_letter_request in gp_letters_request:
        gp_letter_doc = frappe.get_doc("GP Letter Request", gp_letter_request)
        if gp_letter_doc.upload_reminder2 and not gp_letter_doc.upload_reminder3:

            after_four_hour = add_to_date(gp_letter_doc.upload_reminder2, hours=4)

            if get_datetime(frappe.utils.now())>=get_datetime(after_four_hour):

                grd_name = frappe.db.get_single_value('GP Letter Request Setting', 'grd_name')
                grd_number = frappe.db.get_single_value('GP Letter Request Setting', 'grd_number')

                msg = frappe.render_template('one_fm/templates/emails/gp_letter_attachment_reminder.html', context={"candidates": gp_letter_doc.gp_letter_candidates, "grd_name": grd_name, "grd_number": grd_number})
                sender = frappe.get_value("Email Account", filters = {"default_outgoing": 1}, fieldname = "email_id") or None
                recipient = frappe.db.get_single_value('GP Letter Request Setting', 'travel_agent_email')
                cc = frappe.db.get_single_value('GP Letter Request Setting', 'grd_email')

                sendemail(sender=sender, recipients= recipient,
                    content=msg, subject="GP Letter Upload Reminder" ,cc=cc, is_scheduler_email=is_scheduled_event)

                gp_letter_doc.upload_reminder3 = frappe.utils.now()
                gp_letter_doc.save(ignore_permissions = True)


def send_gp_letter_attachment_no_response(is_scheduled_event=True):
    """
    Args:
        is_scheduled_event -> Boolean (Default True) If method is triggered from anywhere else than the scheduled event, Pass "False" to avoid email trigger check from "ONEFM General Setting"
    """
    gp_letters_request = frappe.db.sql_list("select DISTINCT gp_letter_request_reference from `tabGP Letter` where (gp_letter_attachment is NULL or gp_letter_attachment='' ) ")

    for gp_letter_request in gp_letters_request:
        gp_letter_doc = frappe.get_doc("GP Letter Request", gp_letter_request)
        if gp_letter_doc.upload_reminder3 and not gp_letter_doc.upload_reminder4:

            gp_letter_doc.upload_reminder4 = frappe.utils.now()
            gp_letter_doc.save(ignore_permissions = True)

            page_link = get_url(gp_letter_doc.get_url())

            msg = frappe.render_template('one_fm/templates/emails/gp_letter_attachment_no_response.html', context={"page_link": page_link, "gp_letter_request": gp_letter_request})
            sender = frappe.get_value("Email Account", filters = {"default_outgoing": 1}, fieldname = "email_id") or None
            recipient = frappe.db.get_single_value('GP Letter Request Setting', 'grd_email')
            sendemail(sender=sender, recipients= recipient,
                content=msg, subject="GP Letter Upload No Response", is_scheduler_email=is_scheduled_event)

def send_travel_agent_email(is_scheduled_event=True):
    """
    Args:
        is_scheduled_event -> Boolean (Default True) If method is triggered from anywhere else than the scheduled event, Pass "False" to avoid email trigger check from "ONEFM General Setting"
    """
    gp_letters_request = frappe.db.sql_list("select name from `tabGP Letter Request` where (gp_status is NULL or gp_status='' or gp_status='Reject') and (supplier is not NULL or supplier!='') ")

    for gp_letter_request in gp_letters_request:
        gp_letter_doc = frappe.get_doc("GP Letter Request", gp_letter_request)
        if gp_letter_doc.gp_status!='No Response':
            if not gp_letter_doc.sent_date:
                send_gp_email(gp_letter_doc.pid, gp_letter_doc.gp_letter_candidates, gp_letter_request, is_scheduler_email=is_scheduled_event)

                gp_letter_doc.sent_date = frappe.utils.now()
                gp_letter_doc.save(ignore_permissions = True)
            # elif not gp_letter_doc.reminder1:
            #     send_gp_email(gp_letter_doc.pid, gp_letter_doc.gp_letter_candidates, gp_letter_request)

            #     gp_letter_doc.reminder1 = frappe.utils.now()
            #     gp_letter_doc.save(ignore_permissions = True)
            # elif not gp_letter_doc.reminder2:
            #     send_gp_email(gp_letter_doc.pid, gp_letter_doc.gp_letter_candidates, gp_letter_request)

            #     gp_letter_doc.reminder2 = frappe.utils.now()
            #     gp_letter_doc.save(ignore_permissions = True)
            # else:

            #     gp_letter_doc.gp_status = 'No Response'
            #     gp_letter_doc.save(ignore_permissions = True)

            #     page_link = get_url(gp_letter_doc.get_url())
            #
            #     msg = frappe.render_template('one_fm/templates/emails/gp_letter_request_no_response.html', context={"page_link": page_link, "gp_letter_request": gp_letter_request})
            #     sender = frappe.get_value("Email Account", filters = {"default_outgoing": 1}, fieldname = "email_id") or None
            #     recipient = frappe.db.get_single_value('GP Letter Request Setting', 'grd_email')
            #     sendemail(sender=sender, recipients= recipient,
            #         content=msg, subject="GP Letter Request No Response", delayed=False)

def send_gp_letter_reminder(is_scheduled_event=True):
    """
    Args:
        is_scheduled_event -> Boolean (Default True) If method is triggered from anywhere else than the scheduled event, Pass "False" to avoid email trigger check from "ONEFM General Setting"
    """
    gp_letters_request = frappe.db.sql_list("select name from `tabGP Letter Request` where (gp_status is NULL or gp_status='' or gp_status='Reject') and (supplier is not NULL or supplier!='') ")

    for gp_letter_request in gp_letters_request:
        gp_letter_doc = frappe.get_doc("GP Letter Request", gp_letter_request)
        if gp_letter_doc.gp_status!='No Response':
            if gp_letter_doc.sent_date and not gp_letter_doc.reminder1:
                after_three_hour = add_to_date(gp_letter_doc.sent_date, hours=3)
                if get_datetime(frappe.utils.now())>=get_datetime(after_three_hour):
                    send_gp_email(gp_letter_doc.pid, gp_letter_doc.gp_letter_candidates, gp_letter_request, is_scheduler_email=is_scheduled_event)

                    gp_letter_doc.reminder1 = frappe.utils.now()
                    gp_letter_doc.save(ignore_permissions = True)
            if gp_letter_doc.reminder1 and not gp_letter_doc.reminder2:
                after_three_hour = add_to_date(gp_letter_doc.reminder1, hours=3)
                if get_datetime(frappe.utils.now())>=get_datetime(after_three_hour):
                    send_gp_email(gp_letter_doc.pid, gp_letter_doc.gp_letter_candidates, gp_letter_request, is_scheduler_email=is_scheduled_event)

                    gp_letter_doc.reminder2 = frappe.utils.now()
                    gp_letter_doc.save(ignore_permissions = True)
            if gp_letter_doc.reminder2:
                after_three_hour = add_to_date(gp_letter_doc.reminder2, hours=3)
                if get_datetime(frappe.utils.now())>=get_datetime(after_three_hour):
                    send_gp_email(gp_letter_doc.pid, gp_letter_doc.gp_letter_candidates, gp_letter_request, is_scheduler_email=is_scheduled_event)

                    gp_letter_doc.gp_status = 'No Response'
                    gp_letter_doc.save(ignore_permissions = True)

                    page_link = get_url(gp_letter_doc.get_url())

                    msg = frappe.render_template('one_fm/templates/emails/gp_letter_request_no_response.html', context={"page_link": page_link, "gp_letter_request": gp_letter_request})
                    sender = frappe.get_value("Email Account", filters = {"default_outgoing": 1}, fieldname = "email_id") or None
                    recipient = frappe.db.get_single_value('GP Letter Request Setting', 'grd_email')
                    sendemail(sender=sender, recipients= recipient,
                        content=msg, subject="GP Letter Request No Response", is_scheduler_email=is_scheduled_event)





def send_gp_email(pid, candidates, gp_letter_request, is_scheduler_email=False):
    gp_letter_doc = frappe.get_doc("GP Letter Request", gp_letter_request)
    page_link = "http://206.189.228.82/gp_letter_request?pid=" + pid
    # page_link = get_url("/gp_letter_request?pid=" + pid)
    msg = frappe.render_template('one_fm/templates/emails/gp_letter_request.html', context={"page_link": page_link, "candidates": candidates})
    sender = frappe.get_value("Email Account", filters = {"default_outgoing": 1}, fieldname = "email_id") or None
    recipient = frappe.db.get_single_value('GP Letter Request Setting', 'grd_email')

    # my_attachments = [frappe.attach_print('GP Letter Request', gp_letter_request, file_name=gp_letter_doc.excel_sheet_attachment)]

    site_name = cstr(frappe.local.site)
    path = "/home/frappe/frappe-bench/sites/{0}/public/files/{1}.xlsx".format(site_name, gp_letter_request)

    with open(path, "rb") as fileobj:
        filedata = fileobj.read()

    attachments = [{
        'fname': cstr(gp_letter_request)+'.xlsx',
        'fcontent': filedata
    }]

    sendemail(sender=sender, recipients= recipient,
        content=msg, subject="Request for GP Letter | {0}".format(gp_letter_request), attachments=attachments, is_scheduler_email=is_scheduler_email)


def create_gp_letter_request():
    gp_letters = frappe.db.sql_list("select name from `tabGP Letter` where gp_letter_request_reference is NULL or gp_letter_request_reference='' ")
    candidates=[]

    for gp_letter in gp_letters:
        # gp_letter_doc = frappe.get_doc("GP Letter", gp_letter)

        # candidates.append(gp_letter_doc.candidate_name)
        candidates.append(gp_letter)

    if len(candidates)>0:
        supplier_category_val = ''
        supplier_subcategory_val = ''
        supplier_name_val = ''

        services_item_group = frappe.db.sql("select name from `tabItem Group` where parent_item_group='All Item Groups' and item_group_name like '%Services%' ")
        if services_item_group:
            supplier_category_val = services_item_group[0][0]

            travel_agent_group = frappe.db.sql("select name from `tabItem Group` where parent_item_group='{0}' and item_group_name like '%Travel Agent%' ".format(supplier_category_val))
            if travel_agent_group:
                supplier_subcategory_val = travel_agent_group[0][0]

        supplier = frappe.db.get_single_value('GP Letter Request Setting', 'default_supplier')
        if supplier:
            supplier_name_val = supplier

        doc = frappe.new_doc('GP Letter Request')
        for candidate in candidates:
            gp_letter_doc = frappe.get_doc("GP Letter", candidate)

            doc.append("gp_letter_candidates",{
                "gp_letter": candidate,
                "candidate": gp_letter_doc.candidate_name,
            })


        doc.supplier_category = supplier_category_val
        doc.supplier_subcategory = supplier_subcategory_val
        doc.supplier = supplier_name_val
        doc.save(ignore_permissions = True)

        site_name = cstr(frappe.local.site)

        import xlsxwriter
        workbook = xlsxwriter.Workbook('/home/frappe/frappe-bench/sites/{0}/public/files/{1}.xlsx'.format(site_name, doc.name))
        worksheet = workbook.add_worksheet()
        worksheet.write('A1', 'Sr.No')
        worksheet.write('B1', 'Candidate Name In English')
        worksheet.write('C1', 'Candidate Name In Arabic')
        worksheet.write('D1', 'Passport Number')
        worksheet.write('E1', 'Candidate Nationality in Arabic')
        worksheet.write('F1', 'Company Name in Arabic')
        worksheet.set_column('B:F', 22)


        gp_letter_request_doc = frappe.get_doc("GP Letter Request", doc.name)

        row = 1
        column = 0
        for candidate in gp_letter_request_doc.gp_letter_candidates:
            worksheet.write(row, column, candidate.idx)
            worksheet.write(row, column+1, candidate.candidate)
            # column += 1
            row += 1
        workbook.close()

        gp_letter_request_doc.excel_sheet_attachment = "/files/{0}.xlsx".format(doc.name)
        gp_letter_request_doc.save(ignore_permissions = True)


        for gp_letter in gp_letters:
            gp_letter_doc = frappe.get_doc("GP Letter", gp_letter)
            gp_letter_doc.gp_letter_request_reference = doc.name
            gp_letter_doc.save(ignore_permissions = True)

@frappe.whitelist(allow_guest=True)
def leave_appillication_on_submit(doc, method):
    if doc.status == "Approved":
        update_employee_hajj_status(doc, method)


@frappe.whitelist()
def notify_employee(doc, method):
    if doc.workflow_state in ["Approved","Rejected", "Cancelled"]:
        if doc.total_leave_days == 1:
            date = cstr(doc.from_date)
        else:
            date = "from "+cstr(doc.from_date)+" to "+cstr(doc.to_date)

        message = "Hello, Your "+doc.leave_type+" Application "+date+" has been "+doc.workflow_state
        api.push_notification_rest_api_for_leave_application(doc.employee,"Leave Application", message, doc.name)

@frappe.whitelist()
def leave_application_on_cancel(doc, method):
    # Use getdate() to ensure comparison between date objects
    if getdate(doc.from_date) < getdate():
        frappe.db.set_value("Employee", doc.employee, "status", "Active")
    update_employee_hajj_status(doc, method)

def get_leave_payment_breakdown(leave_type):
    leave_type_doc = frappe.get_doc("Leave Type", leave_type)
    return leave_type_doc.one_fm_leave_payment_breakdown if leave_type_doc.one_fm_leave_payment_breakdown else False

def validate_sick_leave_date(doc, method):
    if doc.leave_type and doc.from_date:
        if not check_if_backdate_allowed(doc.leave_type, doc.from_date):
            frappe.throw("You are not allowed to apply for later or previous date.")

@frappe.whitelist()
def check_if_backdate_allowed(leave_type, from_date):
    if frappe.db.get_single_value("HR Settings", "restrict_backdated_leave_application"):
        if leave_type == "Sick Leave"  and from_date != cstr(getdate()):
            allowed_role = frappe.db.get_single_value(
                "HR Settings", "role_allowed_to_create_backdated_leave_application"
            )
            user = frappe.get_doc("User", frappe.session.user)
            user_roles = [d.role for d in user.roles]
            if allowed_role and allowed_role not in user_roles:
                return False
    return True

@frappe.whitelist()
def enable_edit_leave_application(doc):
    if frappe.db.get_single_value("HR Settings", "restrict_backdated_leave_application"):
        allowed_role = frappe.db.get_single_value(
            "HR Settings", "role_allowed_to_create_backdated_leave_application"
        )
        user = frappe.get_doc("User", frappe.session.user)
        user_roles = [d.role for d in user.roles]
        if allowed_role and allowed_role not in user_roles:
            return False
    return True

def validate_leave_type_for_one_fm_paid_leave(doc, method):
    if doc.is_lwp:
        doc.one_fm_is_paid_sick_leave = False
        doc.one_fm_is_paid_annual_leave = False
    elif doc.one_fm_is_paid_sick_leave:
        doc.is_lwp = False
        doc.one_fm_is_paid_annual_leave = False
        doc.one_fm_is_hajj_leave = False
        if not doc.one_fm_paid_sick_leave_deduction_salary_component and not doc.one_fm_leave_payment_breakdown:
            frappe.throw(_('Either Paid Sick Leave Deduction Salary Component or Leave Payment Breakdown is Mandatory'))
    elif doc.one_fm_is_paid_annual_leave:
        doc.is_lwp = False
        doc.one_fm_is_paid_sick_leave = False
        doc.one_fm_is_hajj_leave = False
        if not doc.leave_allocation_matrix:
            frappe.throw(_('Leave Allocation Matrix is Mandatory'))
    elif doc.one_fm_is_hajj_leave:
        doc.one_fm_is_paid_annual_leave = False

@frappe.whitelist(allow_guest=True)
def bereavement_leave_validation(doc, method):
    allocation = frappe.db.sql("select name from `tabLeave Allocation` where leave_type='Bereavement - وفاة' and employee='{0}' and docstatus=1 and '{1}' between from_date and to_date order by to_date desc limit 1".format(doc.employee, nowdate()))
    if allocation:
        allocation_doc = frappe.get_doc('Leave Allocation', allocation[0][0])
        allocation_doc.new_leaves_allocated = allocation_doc.new_leaves_allocated+doc.total_leave_days
        allocation_doc.total_leaves_allocated = allocation_doc.new_leaves_allocated+allocation_doc.unused_leaves
        allocation_doc.save()
        frappe.db.commit()
        print("Increase Bereavement leave balance for employee {0}".format(doc.employee))

        ledger = frappe._dict(
            doctype='Leave Ledger Entry',
            employee=doc.employee,
            leave_type='Bereavement - وفاة',
            transaction_type='Leave Allocation',
            transaction_name=allocation[0][0],
            leaves = doc.total_leave_days,
            from_date = allocation_doc.from_date,
            to_date = allocation_doc.to_date,
            is_carry_forward=0,
            is_expired=0,
            is_lwp=0
        )
        frappe.get_doc(ledger).submit()




@frappe.whitelist(allow_guest=True)
def update_employee_hajj_status(doc, method):
    if doc.leave_type and frappe.db.get_value('Leave Type', doc.leave_type, 'one_fm_is_hajj_leave') == 1:
        if method == "on_submit":
            frappe.db.set_value("Employee", doc.employee, 'went_to_hajj', True)
        if method == "on_cancel":
            frappe.db.set_value("Employee", doc.employee, 'went_to_hajj', False)

@frappe.whitelist(allow_guest=True)
def validate_hajj_leave(doc, method):
    if doc.leave_type and frappe.db.get_value('Leave Type', doc.leave_type, 'one_fm_is_hajj_leave') == 1:
        if frappe.db.get_value('Employee', doc.employee, 'went_to_hajj') == 1:
            frappe.throw(_("You can't apply for hajj leave twice"))

def get_salary_amount(employee):
	salary_amount = 0
	query = """
		select
			name, base
		from
			`tabSalary Structure Assignment`
		where
			employee='{0}' and docstatus=1
		order by
			from_date desc limit 1
	"""
	salary_structure_assignment = frappe.db.sql(query.format(employee), as_dict=True)
	if salary_structure_assignment and len(salary_structure_assignment) > 0:
		salary_amount = salary_structure_assignment[0].base
	return salary_amount

@frappe.whitelist()
def hooked_leave_allocation_builder():
    '''
        Function used to create leave allocations
         - Create Leave Allocation for Employee, who is having a valid leave policy
        Triggered from hooks as daily event
    '''
    # Get Active Employee List and set background job to create leave allocations based on the leave policy
    employee_list = frappe.get_all("Employee", filters={"status": "Active"},
        fields=["name", "date_of_joining", "went_to_hajj", "grade", "leave_policy"])
    frappe.enqueue(leave_allocation_builder, timeout=600, employee_list=employee_list)

def leave_allocation_builder(employee_list):
    '''
        Function used to create leave allocations for a given employee list
         - Create Leave Allocation for Employee, who is having a valid leave policy
        args:
            employee_list: List of Employees with minimum data (name, date_of_joining, went_to_hajj, grade and leave_policy)
    '''
    from hrms.hr.doctype.leave_allocation.leave_allocation import get_leave_allocation_for_period

    # Get Leave Type details (configurations)
    leave_type_details = get_leave_type_details()

    # Iterate Employee List for finidng employee leave policy to create leave allocation
    for employee in employee_list:
        # Get employee Leave Policy Object
        leave_policy = get_employee_leave_policy(employee)

        # Check leave policy and details exists
        if leave_policy and leave_policy.leave_policy_details:

            # Iterate Leave policy details to check if there any Leave Allocation exists, if not then create leave allocation
            for policy_detail in leave_policy.leave_policy_details:
                # Find from_date and to_date to get leave allocation for the current period
                if getdate(add_years(employee.date_of_joining, 1)) > getdate(nowdate()):
                    '''
                        If date of joining + 1 year greater than today, then from_date will be joining date.
                    '''
                    from_date = getdate(employee.date_of_joining)
                else:
                    '''
                        Else, from_date will be sum of joining date and difference in years
                            between the date of joining and today
                    '''
                    datetime1 = get_datetime(getdate(employee.date_of_joining))
                    datetime2 = get_datetime(getdate(nowdate()))

                    time_difference = relativedelta(datetime2, datetime1)
                    difference_in_years = time_difference.years
                    from_date = getdate(add_years(employee.date_of_joining, difference_in_years))

                # to_date is an year of addition to the from date
                to_date = getdate(add_days(add_years(from_date, 1), -1))

                # Check allocation exists for leave type in leave Policy, If not then create leave allocation
                leave_allocated = get_leave_allocation_for_period(employee.name, policy_detail.leave_type, from_date, to_date)
                if not leave_allocated and not (leave_type_details.get(policy_detail.leave_type).is_lwp):
                    create_leave_allocation(employee, policy_detail, leave_type_details, from_date, to_date)

def get_employee_leave_policy(employee):
    '''
        Function used to get leave policy for an employee
        args:
            employee: Object of Employee
        return:
            leave policy Object or False(Boolean)
    '''
    leave_policy = employee.leave_policy
    if not leave_policy and employee.grade:
        '''
            If no leave policy configured in employee and grade is configured in employee,
            get leave policy configured in Employee Grade
        '''
        leave_policy = frappe.db.get_value("Employee Grade", employee.grade, "default_leave_policy")
    if leave_policy:
        return frappe.get_doc("Leave Policy", leave_policy)
    return False

def get_leave_type_details():
    '''
        Function used to get existing leave type details
        return:
            Details of All leave type as dict
    '''
    leave_type_details = frappe._dict()
    leave_types = frappe.get_all("Leave Type",
        fields=["name", "is_lwp", "is_earned_leave", "is_compensatory", "is_carry_forward", "expire_carry_forwarded_leaves_after_days", "one_fm_is_hajj_leave", "one_fm_is_paid_sick_leave", "one_fm_is_paid_annual_leave"])
    for d in leave_types:
        leave_type_details.setdefault(d.name, d)
    return leave_type_details

def get_existing_leave_count(doc):
    ledger_entries = frappe.get_all(
        "Leave Ledger Entry",
        filters={
            "transaction_type": "Leave Allocation",
            "transaction_name": doc.name,
            "employee": doc.employee,
            "company": doc.company,
            "leave_type": doc.leave_type,
            "is_carry_forward": 0,
            "docstatus": 1,
        },
        fields=["SUM(leaves) as total_leaves"],
    )
    return ledger_entries[0].total_leaves if ledger_entries[0].total_leaves else 0

def create_leave_allocation(employee, policy_detail, leave_type_details, from_date, to_date):
	''' Creates leave allocation for the given employee in the provided leave policy '''
	leave_type = policy_detail.leave_type
	new_leaves_allocated = policy_detail.annual_allocation
	carry_forward = 0
	if leave_type_details.get(leave_type).is_carry_forward:
		carry_forward = 1

	# Earned Leaves and Compensatory Leaves are allocated by scheduler, initially allocate 0
	if leave_type_details.get(leave_type).is_earned_leave == 1 or leave_type_details.get(leave_type).is_compensatory == 1:
		new_leaves_allocated = 0

	# Annual Leave allocated by scheduler, initially allocate 0
	if leave_type_details.get(leave_type).one_fm_is_paid_annual_leave == 1:
		# Read the company from the Employee, a scheduler/background context has no meaningful user default
		employee_company = frappe.db.get_value('Employee', employee.name, 'company')
		default_annual_leave_balance = frappe.db.get_value('Company', employee_company, 'default_annual_leave_balance')
		new_leaves_allocated = flt(default_annual_leave_balance)/365

	allocate_leave = True
	# Hajj Leave is allocated for employees who do not perform hajj before
	if leave_type_details.get(leave_type).one_fm_is_hajj_leave == 1 and employee.went_to_hajj:
		allocate_leave = False

	if allocate_leave:
		allocation = frappe.get_doc(dict(
			doctype="Leave Allocation",
			employee=employee.name,
			leave_type=leave_type,
			from_date=from_date,
			to_date=to_date,
			new_leaves_allocated=new_leaves_allocated,
			carry_forward=carry_forward
		))
		try:
			allocation.save(ignore_permissions = True)
			allocation.submit()
		except Exception as e:
			frappe.log_error(message=str(e), title='Leave allocation builder exception against {0}/{1}'.format(employee.name, leave_type))


# Daily Annual Leave accrual: allocations per background job and the timeout of each job (seconds)
LEAVE_ACCRUAL_BATCH_SIZE = 100
LEAVE_ACCRUAL_BATCH_TIMEOUT = 1800


def increase_daily_leave_balance():
    '''
        Function is used to Increase daily leave balance for Annual Leave Allocation
        Triggered from daily scheduler event in hooks
        Annual Leave Allocation:
            It is the Leave Allocation for every employee with a leave type marked true for `Is Paid Annual Leave`
    '''

    # The dispatcher only lists the allocations and enqueues batches on the long queue.
    # The work is NOT done here: one job looping over ~1,900 allocations cannot finish inside a queue timeout.
    try:
        allocation_list = get_paid_annual_leave_allocation_list()
        allocation_names = [d.name for d in allocation_list]

        for start in range(0, len(allocation_names), LEAVE_ACCRUAL_BATCH_SIZE):
            frappe.enqueue(
                "one_fm.utils.increase_daily_leave_balance_for_batch",
                queue="long",
                timeout=LEAVE_ACCRUAL_BATCH_TIMEOUT,
                allocation_names=allocation_names[start:start + LEAVE_ACCRUAL_BATCH_SIZE],
            )

    except Exception as e:
        # No loop variable is referenced here: this handler also runs when building the list itself fails
        frappe.log_error(title="Error dispatching daily Annual Leave accrual", message=f"{e}\n{frappe.get_traceback()}")


def increase_daily_leave_balance_for_batch(allocation_names):
    '''
        Worker for one batch of the daily Annual Leave accrual (enqueued by increase_daily_leave_balance)
        Every allocation is its own unit (savepoint): its document and ledger writes succeed together or are
        rolled back together. The commit happens once, after the whole batch, so a killed job commits nothing
        of the batch and can never leave a committed document with an unwritten ledger.
        args:
            allocation_names: List of Leave Allocation names
    '''
    leave_types = {}
    for name in allocation_names:
        savepoint = "annual_leave_accrual"
        frappe.db.savepoint(savepoint)
        try:
            accrue_daily_leave_for_allocation(name, leave_types)
            frappe.db.release_savepoint(savepoint)
        except Exception as e:
            frappe.db.rollback(save_point=savepoint)
            try:
                frappe.log_error(title=f"Error processing Leave Allocation {name}", message=f"{e}\n{frappe.get_traceback()}")
            except Exception as log_error:
                print(f"Logging failed for Leave Allocation {name}: {str(log_error)}")

    frappe.db.commit()


def accrue_daily_leave_for_allocation(allocation_name, leave_types=None):
    '''
        Add today's accrual to one Leave Allocation and rewrite its ledger. Does not commit.
        args:
            allocation_name: Name of the Leave Allocation
            leave_types: Optional dict cache of Leave Type objects keyed by name
        return: True if the allocation was changed
    '''
    if leave_types is None:
        leave_types = {}

    allocation = frappe.get_doc("Leave Allocation", allocation_name)
    if allocation.leave_type not in leave_types:
        leave_types[allocation.leave_type] = frappe.get_doc("Leave Type", allocation.leave_type)
    leave_type = leave_types[allocation.leave_type]

    earned = get_earned_annual_leave(allocation, leave_type)
    if earned is None:
        return False

    allocation.new_leaves_allocated = earned
    allocation.total_leaves_allocated = allocation.new_leaves_allocated + allocation.unused_leaves

    # Not save(): on a submitted allocation it runs the hrms on_update_after_submit, which inserts
    # its own delta Leave Ledger Entry on top of the one written below, and writes a Version row
    # because Leave Allocation is tracked. Both are per allocation per night, and tabVersion already
    # holds a million Leave Allocation rows. The guards that save() would have run are kept.
    allocation.validate_leave_days_and_dates()
    frappe.db.set_value("Leave Allocation", allocation.name, {
        "new_leaves_allocated": allocation.new_leaves_allocated,
        "total_leaves_allocated": allocation.total_leaves_allocated,
    })

    # Single ledger writer: make the Leave Ledger reflect the Leave Allocation
    update_leave_ledger_for_paid_annual_leave(allocation)
    return True


def get_earned_annual_leave(allocation, leave_type=None, date=None):
    '''
        Annual Leave earned by one allocation as on a date, from the daily rate of the employee company.
        This is the single formula for earned Annual Leave: the nightly accrual and the recalculate
        button on the Leave Allocation form both call it, so they can never disagree.
        args:
            allocation: Object of Leave Allocation
            leave_type: Optional object of Leave Type, fetched from the allocation when not given
            date: Optional date to earn up to, today when not given. Capped at the allocation to_date.
        return: Float of leaves earned, or None when the leave type earns nothing
    '''
    if leave_type is None:
        leave_type = frappe.get_cached_doc("Leave Type", allocation.leave_type)

    # The daily rate is the company annual leave balance over 365 and knows nothing about the leave
    # type, so without this the recalculate endpoint would happily earn Annual Leave onto a Sick
    # Leave allocation and rewrite its ledger. The form button is already limited to Annual Leave,
    # the whitelisted method was not. The nightly job only ever passes a paid annual leave type.
    if not leave_type.one_fm_is_paid_annual_leave:
        return None

    daily_rate = get_new_leave_allocated_for_annual_paid_leave(allocation, leave_type)
    if not daily_rate:
        return None

    # Never earn past the end of the allocation period, the button can be used on a closed allocation
    earn_upto = min(getdate(date or nowdate()), getdate(allocation.to_date))
    days_passed = (earn_upto - getdate(allocation.from_date)).days
    if days_passed < 0:
        return None

    # The day of from_date itself earns, hence days_passed + 1. Unchanged from the original accrual.
    return (days_passed + 1) * daily_rate


def set_annual_leave_accrual_ledger_entry(allocation, leaves):
    '''
        Make the Leave Ledger hold exactly one accrual entry for the allocation, carrying `leaves`.
        The entry is updated in place rather than cancelled and replaced: this runs for every active
        allocation every night, so cancelling and inserting would add a row per allocation per night
        and grow Leave Ledger Entry without bound. Carry forward and expiry rows are not touched.
        args:
            allocation: Object of Leave Allocation
            leaves: Float to store on the accrual entry
    '''
    entry = DocType("Leave Ledger Entry")
    existing = (
        frappe.qb.from_(entry)
        .select(entry.name)
        .where(entry.transaction_type == "Leave Allocation")
        .where(entry.transaction_name == allocation.name)
        .where(entry.docstatus == 1)
        .where(entry.is_expired == 0)
        .where(entry.is_carry_forward == 0)
        .orderby(entry.creation)
    ).run(pluck=True)

    if not existing:
        create_leave_ledger_entry(allocation, {
            'leaves': leaves,
            'from_date': allocation.from_date,
            'to_date': allocation.to_date,
            'is_carry_forward': 0
        }, True)
        return

    # Keep the oldest entry and carry the whole accrual on it
    (
        frappe.qb.update(entry)
        .set(entry.leaves, leaves)
        .set(entry.from_date, allocation.from_date)
        .set(entry.to_date, allocation.to_date)
        .set(entry.modified, now())
        .set(entry.modified_by, frappe.session.user)
        .where(entry.name == existing[0])
    ).run()

    # Collapse the duplicates the old delete-then-insert job left behind
    if len(existing) > 1:
        (
            frappe.qb.update(entry)
            .set(entry.docstatus, 2)
            .set(entry.modified, now())
            .set(entry.modified_by, frappe.session.user)
            .where(entry.name.isin(existing[1:]))
        ).run()


def update_leave_ledger_for_paid_annual_leave(allocation, rebuild_carry_forward=False):
    '''
        Function is used to Update Leave Ledger Entry for Annual Leave Allocation
        After it runs the submitted Leave Ledger Entries of the allocation add up to total_leaves_allocated.
        Does not commit, the caller owns the transaction.
        args:
            allocation: Object of Leave Allocation
            rebuild_carry_forward: Boolean. False (nightly job and the form button): carry forward rows
                are kept as they are. True (repair script): carry forward rows are cancelled too and
                rebuilt from unused_leaves.
    '''
    entry = DocType("Leave Ledger Entry")

    if rebuild_carry_forward:
        # Cancel the carry forward rows only, expiry rows are left alone so expired leave stays expired
        (
            frappe.qb.update(entry)
            .set(entry.docstatus, 2)
            .set(entry.modified, now())
            .set(entry.modified_by, frappe.session.user)
            .where(entry.transaction_type == "Leave Allocation")
            .where(entry.transaction_name == allocation.name)
            .where(entry.docstatus == 1)
            .where(entry.is_expired == 0)
            .where(entry.is_carry_forward == 1)
        ).run()

        carry_forward_leaves = flt(allocation.unused_leaves)
        if carry_forward_leaves:
            expiry_days = frappe.db.get_value("Leave Type", allocation.leave_type, "expire_carry_forwarded_leaves_after_days")
            to_date = getdate(allocation.to_date)
            if expiry_days:
                to_date = min(add_days(getdate(allocation.from_date), expiry_days - 1), to_date)
            create_leave_ledger_entry(allocation, {
                'leaves': carry_forward_leaves,
                'from_date': allocation.from_date,
                'to_date': to_date,
                'is_carry_forward': 1
            }, True)
    else:
        carry_forward_leaves = flt(frappe.db.get_value("Leave Ledger Entry", {
            "transaction_type": "Leave Allocation",
            "transaction_name": allocation.name,
            "docstatus": 1,
            "is_expired": 0,
            "is_carry_forward": 1
        }, "sum(leaves)"))

    # The rest of the allocation sits on the single accrual entry, updated in place
    set_annual_leave_accrual_ledger_entry(allocation, flt(allocation.total_leaves_allocated) - carry_forward_leaves)

def get_new_leave_allocated_for_annual_paid_leave(allocation, leave_type):
    '''
        Function is used to get new leave allocated for annual paid leave
        args:
            allocation: Object of Leave Allocation
            leave_type: Object of Leave Type
        return: Fraction of Allocation
    '''
    new_leaves_allocated = 0

    # Fetch the annual leave balance from the company of the employee in the allocation (not the user default)
    employee_company = frappe.db.get_value('Employee', allocation.employee, 'company')
    employee_annual_leave = flt(frappe.db.get_value('Company', employee_company, 'default_annual_leave_balance'))


    # calculate daily allocation factor
    if employee_annual_leave > 0:
        new_leaves_allocated = employee_annual_leave/365

    # Set Daily Allocation from annual leave dependent leave type and reduction level
    if leave_type.one_fm_annual_leave_allocation_reduction:
        from hrms.hr.doctype.leave_application.leave_application import get_leaves_for_period
        leave_days = 0
        if leave_type.one_fm_paid_sick_leave_type_dependent:
            leave_days += get_leaves_for_period(allocation.employee, leave_type.one_fm_paid_sick_leave_type_dependent, allocation.from_date, allocation.to_date)
        else:
            leave_type_list = frappe.get_all('Leave Type', filters= {'one_fm_is_paid_sick_leave': 1}, fields= ["name"])
            for lt in leave_type_list:
                leave_days += get_leaves_for_period(allocation.employee, lt.name, allocation.from_date, allocation.to_date)

        if leave_days > 0:
            percent_of_reduction = 0
            # Get sorted list of allocation reduction Matrix, since the number of paid sick leave mentioned in the table is start from zero
            allocation_reductions = sorted(leave_type.one_fm_annual_leave_allocation_reduction, key=lambda x: x.number_of_paid_sick_leave)
            for allocation_reduction in allocation_reductions:
                if allocation_reduction.number_of_paid_sick_leave <= leave_days:
                    percent_of_reduction = allocation_reduction.percentage_of_allocation_reduction
            if percent_of_reduction > 0:
                new_leaves_allocated -= new_leaves_allocated * (percent_of_reduction/100)

    return new_leaves_allocated

def get_paid_annual_leave_allocation_list(date=False):
    '''
        Function is used to get paid annual leave allocation
        args:
            date: date
        return: List of Leave Allocation
    '''
    if not date:
        date = getdate(nowdate())
    # Get List of Paid Annual Leave Allocation for a date of a Leave Type (having Is Paid Annual Leave marekd True)
    # Ordered by name so the batches cover the same allocations in the same order every night
    date = getdate(date)
    la = DocType("Leave Allocation")
    lt = DocType("Leave Type")
    query = (
        frappe.qb.from_(la)
        .inner_join(lt).on(la.leave_type == lt.name)
        .select(la.name, la.leave_type)
        .where(lt.one_fm_is_paid_annual_leave == 1)
        .where(la.docstatus == 1)
        .where(la.from_date <= date)
        .where(la.to_date >= date)
        .orderby(la.name)
    )
    return query.run(as_dict=True)

def is_employee_allowed_to_avail_increment_existing_allocation(allocation, leave_type):
    '''
        Function is used to check whether the employee is allowed to avail incrementing the leave allocation
        args:
            allocation: Object of Leave Allocation
            leave_type: Object of Leave Type
        return: Boolean
    '''
    allow_allocation = True
    date = add_to_date(getdate(nowdate()),days=-1)
    # Check if employee absent today then not allow annual leave allocation for today
    is_absent = frappe.db.sql("""select name, status from `tabAttendance` where employee = %s and
        attendance_date = %s and docstatus = 1 and status = 'Absent' """,
        (allocation.employee, date), as_dict=True)
    if is_absent and len(is_absent) > 0:
        allow_allocation = False

    # Get Leave Application for today for the employee in the allocation
    query = """
        select
            name, status, leave_type
        from
            `tabLeave Application`
        where
            employee = %s and (%s between from_date and to_date) and docstatus = 1
    """
    leave_application = frappe.db.sql(query, (allocation.employee, date), as_dict=True)

    '''
        If Leave Application exist for today,
        Check the Leave Allocation Matrix stored inside the Leave Type for allow allocation
    '''
    if leave_application and len(leave_application) > 0:
        allow_allocation = False

        # Check if Leave allocation matrix configured insde the Leave Type
        if leave_type.leave_allocation_matrix:
            for matrix in leave_type.leave_allocation_matrix:
                '''
                    Check if Leave Type in the Matrix and Leave Application Same
                    and if Approval Status in Matrix and Leave Application Status then set allow_allocation as True
                '''
                if matrix.leave_type == leave_application[0].leave_type and matrix.allocate_on_leave_application_status == leave_application[0].status:
                    allow_allocation = True

    return allow_allocation

def get_leave_allocation_records(date, employee=None, leave_type=None):
    conditions = (" and employee='%s'" % employee) if employee else ""
    conditions += (" and leave_type='%s'" % leave_type) if leave_type else ""
    leave_allocation_records = frappe.db.sql("""
        select employee, leave_type, total_leaves_allocated, from_date, to_date
        from `tabLeave Allocation`
        where %s between from_date and to_date and docstatus=1 {0}""".format(conditions), (date), as_dict=1)

    allocated_leaves = frappe._dict()
    for d in leave_allocation_records:
        allocated_leaves.setdefault(d.employee, frappe._dict()).setdefault(d.leave_type, frappe._dict({
            "from_date": d.from_date,
            "to_date": d.to_date,
            "total_leaves_allocated": d.total_leaves_allocated
        }))

    return allocated_leaves


@frappe.whitelist(allow_guest=True)
def get_approved_leaves_for_period(employee, leave_type, from_date, to_date):
    #"
    leave_applications = frappe.db.sql("""
        select name,employee, leave_type, from_date, to_date, total_leave_days
        from `tabLeave Application`
        where employee=%(employee)s and leave_type=%(leave_type)s
            and docstatus=1 and status='Approved'
            and (from_date between %(from_date)s and %(to_date)s
                or to_date between %(from_date)s and %(to_date)s
                or (from_date < %(from_date)s and to_date > %(to_date)s))
    """, {
        "from_date": from_date,
        "to_date": to_date,
        "employee": employee,
        "leave_type": leave_type
    }, as_dict=1)

    leave_days = 0
    for leave_app in leave_applications:
        leave_days += leave_app.total_leave_days

    return leave_days

def round_up(n, decimals=0):
    """Round Up the Number

    Args:
        n : Number
        decimals (int, optional): Round up to.

    Returns:
        [type]: [description]
    """
    multiplier = 10 ** decimals
    return math.ceil(n * multiplier) / multiplier

@frappe.whitelist()
def get_item_code(subitem_group = None ,item_group = None ,cur_item_id = None):
    item_code = ""
    if subitem_group:
        subitem_group_code = frappe.db.get_value('Item Group', subitem_group, 'one_fm_item_group_abbr')
        if subitem_group_code:
            item_code = subitem_group_code
        else:
            frappe.msgprint(_("Set Abbreviation for the Item Group {0}".format(subitem_group)),
                alert=True, indicator='orange')
        if item_group:
            item_group_code = frappe.db.get_value('Item Group', item_group, 'one_fm_item_group_abbr')
            if item_group_code:
                item_code = subitem_group_code+"-"+item_group_code
            else:
                frappe.msgprint(_("Set Abbreviation for the Item Group {0}".format(item_group)),
					alert=True, indicator='orange')
    item_code += ("-"+cur_item_id) if cur_item_id else ""
    return item_code

@frappe.whitelist(allow_guest=True)
def pam_salary_certificate_expiry_date():
    pam_salary_certificate = frappe.db.sql("select name,pam_salary_certificate_expiry_date from `tabPAM Salary Certificate`")
    for pam in pam_salary_certificate:
        date_difference = date_diff(pam[1], getdate(nowdate()))

        page_link = get_url("/app/pam-salary-certificate/" + pam[0])
        setting = frappe.get_doc("PAM Salary Certificate Setting")

        if date_difference>0 and date_difference<setting.notification_start and date_difference%setting.notification_period == 0 :
            frappe.get_doc({
                "doctype":"ToDo",
                # "subject": "PAM salary certificate expiry date",
                "description": "PAM Salary Certificate will Expire after {0} day".format(date_difference),
                "reference_type": "PAM Salary Certificate",
                "reference_name": pam[0],
                "date": pam[1]
            }).insert(ignore_permissions=True)

            print("PAM Salary Certificate will Expire after {0} day".format(date_difference))



@frappe.whitelist(allow_guest=True)
def pam_authorized_signatory():
    pam_authorized_signatory = frappe.db.sql("select name,authorized_signatory_expiry_date from `tabPAM Authorized Signatory List`")
    for pam in pam_authorized_signatory:
        date_difference = date_diff(pam[1], getdate(nowdate()))

        page_link = get_url("/app/pam-authorized-signatory-list/" + pam[0])
        setting = frappe.get_doc("PAM Authorized Signatory Setting")

        if date_difference>0 and date_difference<setting.notification_start and date_difference%setting.notification_period == 0 :
            frappe.get_doc({
                "doctype":"ToDo",
                # "subject": "PAM salary certificate expiry date",
                "description": "PAM Authorized Signatory will Expire after {0} day".format(date_difference),
                "reference_type": "PAM Authorized Signatory List",
                "reference_name": pam[0],
                "date": pam[1]
            }).insert(ignore_permissions=True)

            print("PAM Authorized Signatory will Expire after {0} day".format(date_difference))



@frappe.whitelist(allow_guest=True)
def warehouse_naming_series(doc, method):
    if doc.one_fm_project:
        name = "WRH"
        project_code = frappe.db.get_value('Project', doc.one_fm_project, 'one_fm_project_code')
        if not project_code:
            project_code = create_new_project_code(doc.one_fm_project)
        if project_code:
            name += '-'+project_code
        doc.name = name +'-'+doc.warehouse_code+'-'+doc.warehouse_name

def create_new_project_code(project_id):
	project_code = frappe.db.sql("select one_fm_project_code+1 from `tabProject` order by one_fm_project_code desc limit 1")
	if project_code and len(project_code) > 1 and project_code[0][0]:
		new_project_code = project_code[0][0]
	else:
		new_project_code = '1'
	frappe.db.set_value('Project', project_id, 'one_fm_project_code', str(int(new_project_code)).zfill(4))
	return str(int(new_project_code)).zfill(4)

@frappe.whitelist()
def get_warehouse_children(doctype, parent=None, company=None, is_root=False):
	from erpnext.stock.utils import get_stock_value_from_bin

	if is_root:
		parent = ""

	fields = ['name as value', 'is_group as expandable', 'warehouse_name', 'one_fm_project']
	filters = [
		['docstatus', '<', '2'],
		['ifnull(`parent_warehouse`, "")', '=', parent],
		['company', 'in', (company, None,'')]
	]

	warehouses = frappe.get_list(doctype, fields=fields, filters=filters, order_by='name')

	# return warehouses
	for wh in warehouses:
		wh["balance"] = get_stock_value_from_bin(warehouse=wh.value)
		if company:
			wh["company_currency"] = frappe.db.get_value('Company', company, 'default_currency')
	return warehouses

@frappe.whitelist(allow_guest=True)
def item_group_naming_series(doc, method):
    # doc.name = doc.item_group_code+'-'+doc.item_group_name
    pass

@frappe.whitelist()
def supplier_group_on_update(doc, method):
    """update series list"""
    if doc.abbr:
        set_options = frappe.get_meta('Supplier').get_field("naming_series").options+'\n'+'SUP-'+doc.abbr+'-.######'
        check_duplicate_naming_series(set_options)
        series_list = set_options.split("\n")

        # set in doctype
        set_series_for(doc, 'Supplier', series_list)

        # create series
        map(insert_naming_series, [d.split('.')[0] for d in series_list if d.strip()])
        frappe.db.set_value('Supplier Group', doc.name, 'supplier_naming_series', 'SUP-'+doc.abbr+'-.######')

        frappe.msgprint(_("Series Updated"))

def insert_naming_series(series):
    """insert series if missing"""
    if frappe.db.get_value('Series', series, 'name', order_by="name") == None:
        frappe.db.sql("insert into tabSeries (name, current) values (%s, 0)", (series))

def set_series_for(doc, doctype, ol):
    options = scrub_options_list(ol)

    # update in property setter
    prop_dict = {'options': "\n".join(options)}

    for prop in prop_dict:
        ps_exists = frappe.db.get_value("Property Setter",
            {"field_name": 'naming_series', 'doc_type': doctype, 'property': prop})

        if ps_exists:
            ps = frappe.get_doc('Property Setter', ps_exists)
            ps.value = prop_dict[prop]
            ps.save()
        else:
            ps = frappe.get_doc({
                'doctype': 'Property Setter',
                'doctype_or_field': 'DocField',
                'doc_type': doctype,
                'field_name': 'naming_series',
                'property': prop,
                'value': prop_dict[prop],
                'property_type': 'Text',
                '__islocal': 1
            })
            ps.save()

    frappe.clear_cache(doctype=doctype)

def check_duplicate_naming_series(set_options):
    parent = list(set(
        frappe.db.sql_list("""select dt.name
            from `tabDocField` df, `tabDocType` dt
            where dt.name = df.parent and df.fieldname='naming_series' and dt.name != 'Supplier'""")
        + frappe.db.sql_list("""select dt.name
            from `tabCustom Field` df, `tabDocType` dt
            where dt.name = df.dt and df.fieldname='naming_series' and dt.name != 'Supplier'""")
        ))
    sr = [[frappe.get_meta(p).get_field("naming_series").options, p] for p in parent]
    dt = frappe.get_doc("DocType", 'Supplier')
    options = scrub_options_list(set_options.split("\n"))
    for series in options:
        validate_series(dt, series)
        for i in sr:
            if i[0]:
                existing_series = [d.split('.')[0] for d in i[0].split("\n")]
                if series.split(".")[0] in existing_series:
                    frappe.throw(_("Series {0} already used in {1}").format(series,i[1]))

def scrub_options_list(ol):
    options = list(filter(lambda x: x, [cstr(n).strip() for n in ol]))
    return options

@frappe.whitelist(allow_guest=True)
def item_naming_series(doc, method):
    doc.name = doc.item_code


@frappe.whitelist()
def before_insert_warehouse(doc, method):
    set_warehouse_code(doc)

def set_warehouse_code(doc):
    if doc.one_fm_project:
        query = """
            select
                warehouse_code+1
            from
                `tabWarehouse`
            where one_fm_project = '{0}'
            order by
                warehouse_code
            desc limit 1
        """
        new_warehouse_code = frappe.db.sql(query.format(doc.one_fm_project))
        if new_warehouse_code:
            new_warehouse_code_final = new_warehouse_code[0][0]
        else:
            new_warehouse_code_final = '1'
        doc.warehouse_code = str(int(new_warehouse_code_final)).zfill(4)

@frappe.whitelist()
def after_insert_item_group(doc, method):
    if doc.parent_item_group and doc.parent_item_group != 'All Item Group':
        set_item_group_description_form_parent(doc)
    doc.save(ignore_permissions=True)

@frappe.whitelist()
def before_insert_item(doc, method):
    if not doc.item_id:
        set_item_id(doc)
    if not doc.item_code and doc.item_id:
        doc.item_code = get_item_code(doc.subitem_group, doc.item_group, doc.item_id)

@frappe.whitelist()
def validate_item(doc, method):
    final_description = doc.description
    if not doc.item_barcode:
        doc.item_barcode = doc.item_code
    if not doc.parent_item_group:
        doc.parent_item_group = "All Item Groups"

    if doc.subitem_group == "Service":
        doc.is_stock_item = 0

    doc.description = final_description
    doc.change_request = False
    item_approval_workflow_notification(doc)

def item_approval_workflow_notification(doc):
	if doc.is_stock_item and not doc.variant_of and doc.workflow_state=='Pending Approval':
		users = get_users_with_role('Purchase Officer')
		filtered_users = []
		for user in users:
			if has_permission(doctype='Item', user=user):
				filtered_users.append(user)
		if filtered_users and len(filtered_users) > 0:
			send_workflow_action_email(doc, filtered_users)

def set_item_id(doc):
    next_item_id = "000000"
    item_id = get_item_id_series(doc.subitem_group, doc.item_group)
    if item_id:
        next_item_id = str(int(item_id)+1)
        for i in range(0, 6-len(next_item_id)):
            next_item_id = '0'+next_item_id
    doc.item_id = next_item_id

def set_item_description(doc):
    final_description = ""
    # For Uniform Import
    if doc.uniform_type or doc.uniform_type_description:
        doc.have_uniform_type_and_description = True
    if not doc.item_descriptions:
        if doc.description3:
            child_description = doc.append('item_descriptions')
            child_description.description_attribute = "Size"
            child_description.value = doc.description3
        if doc.description4:
            child_description = doc.append('item_descriptions')
            child_description.description_attribute = "Color"
            child_description.value = doc.description4
        if doc.description5:
            child_description = doc.append('item_descriptions')
            child_description.description_attribute = "Material"
            child_description.value = doc.description5
        if doc.final_description:
            child_description = doc.append('item_descriptions')
            child_description.description_attribute = "Gender"
            child_description.value = doc.final_description


    if doc.one_fm_project:
        final_description+=doc.one_fm_project
    if doc.one_fm_designation:
        final_description+=(' - ' if final_description else '')+doc.one_fm_designation
    if doc.uniform_type:
        final_description+=(' - ' if final_description else '')+doc.uniform_type
    if doc.uniform_type_description:
        final_description+=(' - ' if final_description else '')+doc.uniform_type_description
    for item in doc.item_descriptions:
        final_description+=(' - ' if final_description else '')+item.value
    if doc.other_description:
        final_description+=(' - ' if final_description else '')+doc.other_description
    doc.description = final_description

def set_item_group_description_form_parent(doc):
    parent = frappe.get_doc('Item Group', doc.parent_item_group)
    doc.is_fixed_asset = parent.is_fixed_asset
    if parent.is_fixed_asset and parent.asset_category and not doc.asset_category:
        doc.asset_category = parent.asset_category
    if not doc.one_fm_item_group_descriptions and parent.one_fm_item_group_descriptions:
        for desc in parent.one_fm_item_group_descriptions:
            item_group_description = doc.append('one_fm_item_group_descriptions')
            item_group_description.description_attribute = desc.description_attribute
            item_group_description.from_parent = True

@frappe.whitelist(allow_guest=True)
def validate_get_item_group_parent(doc, method):
    # first_parent = doc.parent_item_group
    # second_parent = frappe.db.get_value('Item Group', {"name": first_parent}, 'parent_item_group')
    #
    # if first_parent == 'All Item Groups' or second_parent == 'All Item Groups':
    #     doc.is_group = 1
    new_item_group_code_final = '1'
    new_item_group_code = frappe.db.sql("select item_group_code+1 from `tabItem Group` where parent_item_group ='{0}' order by item_group_code desc limit 1".format(doc.parent_item_group))
    if new_item_group_code:
        new_item_group_code_final = new_item_group_code[0][0]
    if not new_item_group_code_final:
        new_item_group_code_final = '1'

    doc.item_group_code = str(int(new_item_group_code_final)).zfill(3)


@frappe.whitelist(allow_guest=True)
def get_item_id_series(subitem_group, item_group):
    # Check all item groups that share the same abbreviation within the same subitem_group
    item_group_abbr = frappe.db.get_value('Item Group', item_group, 'one_fm_item_group_abbr')
    if item_group_abbr:
        abbr_item_group_list = frappe.db.get_list('Item Group', {'one_fm_item_group_abbr': item_group_abbr})
        if abbr_item_group_list:
            item_id_list = []
            for abbr_item_group in abbr_item_group_list:
                # IMPORTANT: We must filter by subitem_group to prevent pulling item_id's from other subitem sequences (e.g. SER-CIV)
                item_id = frappe.db.sql("select item_id from `tabItem` where subitem_group='{0}' and item_group='{1}' order by item_id desc limit 1".format(subitem_group, abbr_item_group['name']))
                if item_id:
                    item_id_list.append(item_id[0][0])
            if item_id_list:
                return get_sorted_item_id(item_id_list)

    # Fallback to the current subitem_group & item_group if it doesn't have an abbreviation but has items
    previous_item_id = frappe.db.sql("select item_id from `tabItem` where subitem_group='{0}' and item_group='{1}' order by item_id desc limit 1".format(subitem_group, item_group))
    if previous_item_id:
        return previous_item_id[0][0]
    
    return '0000'

def get_sorted_item_id(item_id_list):
    max = item_id_list[0]
    for item_id in item_id_list:
        if item_id > max:
            max = item_id
    return max

def filter_uniform_type_description(doctype, txt, searchfield, start, page_len, filters):
	query = """
		select
			parent
		from
			`tabUniform Description Type`
		where
			uniform_type = %(uniform_type)s and uniform_type like %(txt)s
			limit %(start)s, %(page_len)s"""
	return frappe.db.sql(query,
		{
			'uniform_type': filters.get("uniform_type"),
			'start': start,
			'page_len': page_len,
			'txt': "%%%s%%" % txt
		}
	)

def validate_job_applicant(doc, method):
    # update night shift
    if doc.one_fm_night_shift:
        frappe.db.set_value("Job Applicant", doc.name, "one_fm_night_shift", doc.one_fm_night_shift)

    from one_fm.one_fm.utils import check_mendatory_fields_for_grd_and_recruiter
    check_mendatory_fields_for_grd_and_recruiter(doc, method)#fix visa 22
    # validate_pam_file_number_and_pam_designation(doc, method)
    validate_transferable_field(doc)
    set_job_applicant_fields(doc)
    # Marking an applicant "Shortlisted" creates a Draft Job Offer, and "Selected"
    # issues/submits it (on_update_job_applicant), both of which are internal
    # recruiter decisions, not the candidate's own KYC submission -- full
    # completeness is enforced at the Job Offer level instead, once it's actually
    # being submitted to the candidate (JobOfferOverride.validate()'s docstatus gate).
    # "Selected" stays exempt too (not just "Shortlisted", matching version-15)
    # for Bulk Recruitment ERFs, where an applicant can be Selected directly
    # without ever passing through Shortlisted first.
    if not doc.one_fm_is_easy_apply and doc.one_fm_applicant_status not in ("Shortlisted", "Selected"):
        validate_mandatory_fields(doc)
    set_job_applicant_status(doc, method)
    if doc.is_new():
        set_erf_days_off_details(doc)
        set_childs_for_application_web_form(doc, method)
    elif not doc.one_fm_documents_required:
        set_required_documents(doc, method)
    if frappe.session.user != 'Guest' and not doc.one_fm_is_easy_apply:
        validate_mandatory_childs(doc)
    if doc.one_fm_number_of_kids and doc.one_fm_number_of_kids > 0:
        """This part is comparing the number of children with the listed children details in the table and ask user to add all childrens"""
        if doc.one_fm_number_of_kids != len(doc.one_fm_kids_details):
            frappe.throw("Please List All Children in the Table.")

def set_erf_days_off_details(doc):
    pass

def validate_pam_file_number_and_pam_designation(doc, method):
    if doc.one_fm_erf:
        pam_file_number,pam_designation = frappe.db.get_value('ERF',{'name':doc.one_fm_erf},['pam_file_number','pam_designation'])
        if pam_file_number and pam_designation:
            doc.one_fm_erf_pam_file_number = pam_file_number
            doc.one_fm_erf_pam_designation = pam_designation


def validate_transferable_field(doc):
    if doc.one_fm_applicant_is_overseas_or_local != 'Local':
        doc.one_fm_is_transferable = ''

def validate_mandatory_childs(doc):
    if doc.one_fm_languages:
        for language in doc.one_fm_languages:
            if not language.read or float(language.read) == 0 or not language.write or float(language.write) == 0 or not language.speak or float(language.speak) == 0:
                frappe.throw(_("Language - Row {0}: Should Rate You Read, Write and Speak for {1}".format(language.idx, language.language_name)))

    if doc.one_fm_designation_skill:
        for skill in doc.one_fm_designation_skill:
            if not skill.one_fm_proficiency or float(skill.one_fm_proficiency) <= 0.0:
                frappe.throw(_("Basic Skills - Row {0}: Should Rate Proficiency for Skill {1}".format(skill.idx, skill.skill)))

def set_childs_for_application_web_form(doc, method):
    set_required_documents(doc, method)
    set_job_basic_skill(doc, method)
    set_job_languages(doc, method)

def set_job_languages(doc, method):
    if not doc.one_fm_languages:
        languages = False
        if doc.job_title:
            job = frappe.get_doc('Job Opening', doc.job_title)
            if job.one_fm_languages:
                languages = job.one_fm_languages
        elif doc.one_fm_erf and not languages:
            erf = frappe.get_doc('ERF', doc.one_fm_erf)
            if erf.languages:
                languages = erf.languages
        if languages:
            set_languages(doc, languages)

def set_languages(doc, languages):
    for language in languages:
        lang = doc.append('one_fm_languages')
        lang.language = language.language
        lang.language_name = language.language_name
        lang.speak = 0
        lang.read = 0
        lang.write = 0

def set_job_basic_skill(doc, method):
    if not doc.one_fm_designation_skill:
        designation_skill = False
        if doc.job_title:
            job = frappe.get_doc('Job Opening', doc.job_title)
            if job.one_fm_designation_skill:
                designation_skill = job.one_fm_designation_skill
        elif doc.one_fm_erf and not designation_skill:
            erf = frappe.get_doc('ERF', doc.one_fm_erf)
            if erf.designation_skill:
                designation_skill = erf.designation_skill
        if designation_skill:
            set_designation_skill(doc, designation_skill)

def set_designation_skill(doc, skills):
    for designation_skill in skills:
        skill = doc.append('one_fm_designation_skill')
        skill.skill = designation_skill.skill

def set_required_documents(doc, method):
    if not doc.one_fm_documents_required:
        filters = {}
        source_of_hire = 'Overseas'
        if doc.one_fm_nationality == 'Kuwaiti':
            source_of_hire = 'Kuwaiti'
        elif doc.one_fm_have_a_valid_visa_in_kuwait:
            source_of_hire = 'Local'
        if doc.one_fm_have_a_valid_visa_in_kuwait and doc.one_fm_visa_type:
            filters['visa_type'] = doc.one_fm_visa_type
        filters['source_of_hire'] = source_of_hire

        from one_fm.one_fm.doctype.recruitment_document_checklist.recruitment_document_checklist import get_recruitment_document_checklist
        document_checklist_obj = get_recruitment_document_checklist(filters)
        document_checklist = False
        if document_checklist_obj and document_checklist_obj.recruitment_documents:
            document_checklist = document_checklist_obj.recruitment_documents
        if document_checklist:
            for checklist in document_checklist:
                doc_required = doc.append('one_fm_documents_required')
                fields = ['document_required', 'required_when', 'or_required_when', 'type_of_copy', 'or_type_of_copy', 'not_mandatory']
                for field in fields:
                    doc_required.set(field, checklist.get(field))

def set_job_applicant_fields(doc):
    doc.email_id = doc.one_fm_email_id

def validate_mandatory_fields(doc):
    field_list = [{'First Name':'one_fm_first_name'}, {'Last Name':'one_fm_last_name'}, {'Passport Number':'one_fm_passport_number'},
                {'Place of Birth':'one_fm_place_of_birth'}, {'Email ID':'one_fm_email_id'},
                # {"First Name in Arabic": "one_fm_first_name_in_arabic"}, {"Last Name in Arabic": "one_fm_last_name_in_arabic"},
                {'Marital Status':'one_fm_marital_status'}, {'Passport Holder of':'one_fm_passport_holder_of'},
                {'Passport Issued on':'one_fm_passport_issued'}, {'Passport Expires on ':'one_fm_passport_expire'},
                {'Gender':'one_fm_gender'}, {'Religion':'one_fm_religion'},
                {'Date of Birth':'one_fm_date_of_birth'}, {'Educational Qualification':'one_fm_educational_qualification'},
                {'University / School':'one_fm_university'}]

    field_list.extend(get_mandatory_for_dependent_fields(doc))
    mandatory_fields = []
    for fields in field_list:
        for field in fields:
            if not doc.get(fields[field]):
                mandatory_fields.append(field)

    if len(mandatory_fields) > 0:
        message = 'Mandatory fields required in Job Applicant<br><br><ul>'
        for mandatory_field in mandatory_fields:
            message += '<li>' + mandatory_field +'</li>'
        message += '</ul>'
        frappe.throw(message)

def get_mandatory_for_dependent_fields(doc):
    field_list = []
    field_list.extend(get_mandatory_fields_current_employment(doc))
    field_list.extend(get_mandatory_fields_visa_details(doc))
    field_list.extend(get_mandatory_fields_contact_details(doc))
    field_list.extend(get_mandatory_fields_work_details(doc))
    return field_list

def get_mandatory_fields_work_details(doc):
    field_list = []
    if doc.one_fm_erf:
        erf = frappe.get_doc('ERF', doc.one_fm_erf)
        if erf.shift_working:
            field_list.append({'Rotation Shift': 'one_fm_rotation_shift'})
        if erf.night_shift:
            field_list.append({'Night Shift': 'one_fm_night_shift'})
        if erf.travel_required:
            if erf.type_of_travel:
                field_list.append({'Type of Travel': 'one_fm_type_of_travel'})
            if erf.driving_license_required:
                field_list.append({'Type of Driving License': 'one_fm_type_of_driving_license'})
    return field_list

def get_mandatory_fields_contact_details(doc):
    # if not doc.one_fm_is_agency_applying:
    #     return [{'Country Code for Primary Contact Number': 'one_fm_country_code'},
    #         {'Primary Contact Number': 'one_fm_contact_number'}]
    return []

def get_mandatory_fields_visa_details(doc):
    if doc.one_fm_have_a_valid_visa_in_kuwait:
        return [{'Visa Type': 'one_fm_visa_type'}, {'Civil ID Number': 'one_fm_cid_number'},
            {'Civil ID Valid Till': 'one_fm_cid_expire'}]
    return []

def get_mandatory_fields_current_employment(doc):
    if doc.one_fm_i_am_currently_working:
        return [{'Current Employeer': 'one_fm_current_employer'}, {'Employment Start Date': 'one_fm_employment_start_date'},
            {'Employment End Date': 'one_fm_employment_end_date'}, {'Current Job Title': 'one_fm_current_job_title'},
            {'Current Salary in KWD': 'one_fm_current_salary'}, {'Country of Employment': 'one_fm_country_of_employment'},
            {'Notice Period in Days': 'one_fm_notice_period_in_days'}
        ]
    return []

def set_job_applicant_status(doc, method):
    if doc.one_fm_applicant_status != 'Selected':
        if doc.one_fm_documents_required:
            verified = True
            exception = False
            status = 'Verified'
            for document_required in doc.one_fm_documents_required:
                if not document_required.received:
                    if not document_required.exception:
                        status = 'Not Verified'
                    else:
                        status = 'Verified - With Exception'
            doc.one_fm_document_verification = status

def on_update_job_applicant(doc, method):
    if doc.status in ["Rejected"]:
        return
    if doc.one_fm_applicant_status == "Selected":
        issue_job_offer_for_applicant(doc.name)
    elif doc.one_fm_applicant_status == "Shortlisted":
        create_draft_job_offer_for_applicant(doc.name)

def create_draft_job_offer_for_applicant(job_applicant):
    """Create a Draft Job Offer as soon as an applicant is Shortlisted, so it's
    ready to be reviewed/edited before being issued to the candidate on Selection.
    Silently skips (rather than throwing) if day-off details aren't set yet --
    shortlisting must not be blocked by that."""
    if frappe.db.exists('Job Offer', {'job_applicant': job_applicant, 'docstatus': ['<', 2]}):
        return
    job_app = frappe.get_doc('Job Applicant', job_applicant)
    if not job_app.number_of_days_off or not job_app.day_off_category:
        return
    if job_app.day_off_category == "Weekly" and frappe.utils.cint(job_app.number_of_days_off) > 7:
        return
    elif job_app.day_off_category == "Monthly" and frappe.utils.cint(job_app.number_of_days_off) > 30:
        return
    _insert_job_offer_from_applicant(job_app)

def issue_job_offer_for_applicant(job_applicant):
    """When an applicant is Selected: submit the existing Draft Job Offer for
    candidate response (preserving any manual edits, e.g. changed salary), or
    create one if none exists yet (legacy path for applicants selected without
    ever being shortlisted first)."""
    existing_offer = frappe.db.exists('Job Offer', {'job_applicant': job_applicant, 'docstatus': ['<', 2]})
    if existing_offer:
        job_offer = frappe.get_doc('Job Offer', existing_offer)
        if job_offer.docstatus == 0 and job_offer.workflow_state == "Open":
            from frappe.model.workflow import apply_workflow
            # Guest-triggered (e.g. the magic-link candidate self-service form
            # marking a Bulk Recruitment applicant Selected) has no Job Offer
            # workflow-transition permission of its own. Same elevation already
            # used in JobOfferOverride.submit_job_offer_to_candidate() for this
            # exact scenario.
            if frappe.session.user == "Guest":
                frappe.set_user("Administrator")
            apply_workflow(job_offer, "Submit for Candidate Response")
        return

    job_app = frappe.get_doc('Job Applicant', job_applicant)
    if not job_app.number_of_days_off:
        frappe.throw(_("Please set the number of days off."))
    if job_app.day_off_category == "Weekly" and frappe.utils.cint(job_app.number_of_days_off) > 7:
        frappe.throw(_("Number of days off cannot be more than a Week!"))
    elif job_app.day_off_category == "Monthly" and frappe.utils.cint(job_app.number_of_days_off) > 30:
        frappe.throw(_("Number of days off cannot be more than a Month!"))
    _insert_job_offer_from_applicant(job_app)

def _insert_job_offer_from_applicant(job_app):
    job_offer = frappe.new_doc('Job Offer')
    job_offer.job_applicant = job_app.name
    job_offer.employment_type = job_app.employment_type
    job_offer.applicant_name = job_app.applicant_name
    job_offer.day_off_category = job_app.day_off_category
    job_offer.number_of_days_off = job_app.number_of_days_off
    job_offer.designation = job_app.designation
    job_offer.offer_date = today()
    if job_app.one_fm_erf:
        erf = frappe.get_doc('ERF', job_app.one_fm_erf)
        set_erf_details(job_offer, erf, job_app)
    # Guest-triggered (magic-link candidate self-service) has no Job Offer
    # create permission of its own -- Recruiter/HR User (the desk-side
    # triggers) already do, so this bypass only ever matters for Guest.
    job_offer.save(ignore_permissions=(frappe.session.user == "Guest"))

def set_erf_details(job_offer, erf, job_app):
    job_offer.erf = erf.name
    if not job_offer.designation:
        job_offer.designation = erf.designation
    job_offer.one_fm_provide_accommodation_by_company = erf.provide_accommodation_by_company
    job_offer.one_fm_provide_transportation_by_company = erf.provide_transportation_by_company
    job_offer.reports_to = erf.reports_to
    job_offer.shift_working = erf.shift_working
    job_offer.operations_shift = erf.operations_shift
    set_salary_details(job_offer, erf)
    set_other_benefits_to_terms(job_offer, erf, job_app)

def set_salary_details(job_offer, erf):
    job_offer.one_fm_provide_salary_advance = erf.provide_salary_advance
    total_amount = 0
    job_offer.base = erf.base
    for salary in erf.salary_details:
        total_amount += salary.amount
        salary_details = job_offer.append('one_fm_salary_details')
        salary_details.salary_component = salary.salary_component
        salary_details.amount = salary.amount
    job_offer.one_fm_job_offer_total_salary = total_amount

def set_other_benefits_to_terms(job_offer, erf, job_app):
    options = {
        'provide_mobile_with_line':'Mobile with Line', 'provide_health_insurance':'Health Insurance',
        'provide_company_insurance': 'Company Insurance', 'provide_laptop_by_company': 'Personal Laptop',
        'provide_vehicle_by_company': 'Personal Vehicle', 'provide_accommodation_by_company': 'Accommodation',
        'provide_transportation_by_company': 'Transportation'
    }

    for option in options:
        if erf.get(option):
            terms = job_offer.append('offer_terms')
            terms.offer_term = options[option]
            terms.value = 'Company Provided'

    hours = erf.shift_hours if erf.shift_hours else 9
    vacation_days = erf.vacation_days if erf.vacation_days else 30
    terms = job_offer.append('offer_terms')
    terms.offer_term = 'Working Hours'
    terms.value = str(hours)+' hours a day, (Subject to Operational Requirements), '+str(job_app.number_of_days_off)+' days off per '+str(job_app.day_off_category)
    terms = job_offer.append('offer_terms')
    terms.offer_term = 'Annual Leave'
    terms.value = '('+str(vacation_days)+') days paid leave, as per Kuwait Labor Law (Private Sector)'
    terms = job_offer.append('offer_terms')
    terms.offer_term = 'Probation Period'
    terms.value = '(100) working days'

@frappe.whitelist(allow_guest=True)
def get_job_opening(job_opening_id):
    return frappe.get_doc('Job Opening', job_opening_id)

@frappe.whitelist(allow_guest=True)
def get_erf(erf_id):
    return frappe.get_doc('ERF', erf_id)

def get_applicant():
    return frappe.get_value("Job Applicant",{"one_fm_email_id": frappe.session.user}, "name")

def applicant_has_website_permission(doc, ptype, user, verbose=False):
    if doc.name == get_applicant():
        return True
    else:
        return False

@frappe.whitelist(allow_guest=True)
def check_if_user_exist_as_desk_user(user):
    user_exist = frappe.db.exists('User', user)
    if user_exist:
        return frappe.db.get_value('User', user_exist, 'user_type')
    return False

def get_job_applicant_transferable_overseas(applicant):
    job_applicant = frappe.get_doc('Job Applicant', applicant)
    result = {'overseas': False, 'transferable': False}
    if job_applicant.one_fm_applicant_is_overseas_or_local:
        result['overseas'] = job_applicant.one_fm_applicant_is_overseas_or_local
        if job_applicant.one_fm_is_transferable:
            result['transferable'] = job_applicant.one_fm_is_transferable
    return result

def validate_applicant_overseas_transferable(applicant):
    transferable_details = get_job_applicant_transferable_overseas(applicant)
    if not transferable_details['overseas']:
        frappe.throw(_('Mark the Applicant is Overseas or Local'))
    elif transferable_details['overseas'] == 'Local':
        if not transferable_details['transferable']:
            frappe.throw(_('Mark the Applicant is Transferable or Not'))
        if transferable_details['transferable'] == "No":
            frappe.throw(_("Applicant is Not Transferable"))

@frappe.whitelist()
def update_warehouse_contact(doc, method):
    update_store_keeper_warehouse_contact(doc)
    update_project_warehouse_contact(doc)

def update_store_keeper_warehouse_contact(doc):
    '''
        Method to set warehosue contact from employee
        arsgs:
            doc: object of Warehouse DocType
        result: Link the user(linked with employee/store keeper) contact with the warehouse
    '''
    # Check if store keeper employee is set in warehouse
    if doc.one_fm_store_keeper:
        # Get the contacts linked to the store keeper
        contacts = get_employee_user_contact(doc.one_fm_store_keeper)
        # Link each contact to the warehouse
        for contact in contacts:
            link_contact_to_warehouse(doc.name, contact.name)

def get_employee_user_contact(employee):
    '''
        Method to get the contact linked with the user of the employee
        args:
            employee: name of the employee doc object
        return: the list of contact linekd with the user in employee or empty list
    '''
    # Get employee user id
    user = frappe.db.get_value("Employee", employee, "user_id")
    if user:
        # Get the contacts linked to the user an returns
        return frappe.get_list("Contact", {"user": user})
    return []


def update_project_warehouse_contact(doc):
    '''
        Method to set warehosue contact from operations site of the given project
        arsgs:
            doc: object of Warehouse DocType
        result: Link operations site POC contact with the warehouse
    '''
    if doc.one_fm_project and doc.one_fm_site:
        # Get the operations site linked with the warehouse
        site = frappe.get_doc("Operations Site", doc.one_fm_site)
        # Link each poc(contact) in the site to the warehouse
        for poc in site.poc:
            if poc.poc:
                link_contact_to_warehouse(doc.name, poc.poc)


def link_contact_to_warehouse(warehouse_name, contact_name, link=True):
    '''
        Method to link contact with warehouse
        args:
            warehouse_name: ID of warehouse doc
            contact_name: ID of contact doc
            link: Boolean, True(Link the contact and warehouse), False(Unlink the contact and warehouse)
        result: Link contact with the given warehouse
    '''
    # Check if the warehouse linked with the contact
    linked = frappe.db.exists("Contact", [
        ["Dynamic Link", "link_doctype", "=", "Warehouse"],
        ["Dynamic Link", "link_name", "=", warehouse_name],
        ["name", "=", contact_name],
    ])

    if link and not linked:
        # Link warehouse to the contact links
        name = make_autoname("hash", "Dynamic Link") # Get the name for the Dynamic Link table
        owner = frappe.session.user
        creation = now()
        query = f"""
            Insert Into
                `tabDynamic Link`
                (
                    `name`, `link_doctype`, `link_name`, `owner`, `modified_by`, `creation`, `modified`,
                    `link_title`, `parent`, `parenttype`, `parentfield`
                )
            Values
                (
                    '{name}', 'Warehouse', '{warehouse_name}', '{owner}', '{owner}', '{creation}', '{creation}',
                    '{warehouse_name}', '{contact_name}', 'Contact', 'links'
                )
        """
        frappe.db.sql(query)

    if not link and linked:
        # Unlink the contact and warehouse
        query = '''
            delete from
                `tabDynamic Link`
            where
                link_doctype="Warehouse" and link_name="{0}" and parent="{1}" and parenttype="Contact"
        '''
        frappe.db.sql(query.format(warehouse_name, contact_name))

def validate_warehouse(doc, method):
    if not doc.is_new():
        # pass
        unlink_warehouse_from_contact(doc)

def unlink_warehouse_from_contact(doc):
    '''
        Method to unlink the contact from warehouse if there is change in store keeper or project site
        args:
            doc: object of Warehouse
    '''
    # Get the previous store keeper set in the warehouse
    previous_store_keeper = frappe.db.get_value("Warehouse", doc.name, "one_fm_store_keeper")
    if previous_store_keeper and previous_store_keeper != doc.one_fm_store_keeper:
        contacts = get_employee_user_contact(previous_store_keeper)
        # Unlink each contact from the warehouse
        for contact in contacts:
            link_contact_to_warehouse(doc.name, contact.name, False)

    # Get the previous site set in the warehouse
    previous_site = frappe.db.get_value("Warehouse", doc.name, "one_fm_site")
    if previous_site and previous_site != doc.one_fm_site:
        # Get the operations site linked with the warehouse
        site = frappe.get_doc("Operations Site", previous_site)
        # Unlink each poc(contact) in the site from the warehouse
        for poc in site.poc:
            if poc.poc:
                link_contact_to_warehouse(doc.name, poc.poc, False)

def validate_iban_is_filled(doc, method):
    if not doc.iban and doc.workflow_state == 'Active Account':
        frappe.throw(_("Please Set IBAN before you Mark Open the Bank Account"))

# Assigns Draft Bank Accounts; its ToDo is cancelled here, not by the rule (see below).
BANK_ACCOUNT_DRAFT_RULE = "Action Draft - HR User"


def bank_account_on_update(doc, method):
    update_onboarding_doc_for_bank_account(doc)
    if doc.workflow_state != "Draft":
        close_bank_account_draft_todos(doc)
    if doc.workflow_state == "Open Request":
        notify_payroll_officer(doc)


def close_bank_account_draft_todos(doc):
    """Cancel the draft rule's own ToDo once the account leaves Draft.

    The rule's unassign/close conditions would cancel every ToDo on the account,
    including the Payroll Officer's added on Open Request. Cancelled, not Closed:
    assignment_rule.apply reopens Closed ToDos when no close_condition matches.
    """
    for todo in frappe.get_all(
        "ToDo",
        filters={
            "reference_type": doc.doctype,
            "reference_name": doc.name,
            "assignment_rule": BANK_ACCOUNT_DRAFT_RULE,
            "status": "Open",
        },
        fields=["name", "allocated_to"],
    ):
        assign_to.set_status(
            doc.doctype, doc.name, todo=todo.name, assign_to=todo.allocated_to,
            status="Cancelled", ignore_permissions=True,
        )


def bank_account_on_trash(doc, method):
    if doc.onboard_employee:
        oe = frappe.get_doc('Onboard Employee', doc.onboard_employee)
        oe.bank_account = ''
        oe.bank_account_progress = 0
        oe.bank_account_docstatus = ''
        oe.bank_account_status = ''
        oe.account_name = doc.account_name
        oe.bank = doc.bank
        oe.save(ignore_permissions=True)

def update_onboarding_doc_for_bank_account(doc):
    """Sync the Bank Account state onto its Onboard Employee.

    Skipped entirely once the Onboard Employee has moved past the "Bank Account"
    stage of its workflow (or is cancelled), and skipped when nothing would
    actually change, so a Bank Account save does not needlessly re-save (and
    re-validate) the Onboard Employee.
    """
    if not doc.onboard_employee:
        return

    # Onboard Employee workflow states at/after which the bank account step is done
    ONBOARDING_STATES_PAST_BANK_ACCOUNT = ("Mobile App Enrolment", "Completed", "Cancelled")

    progress_wf_list = {
        "Draft": 0,
        "Open Request": 30,
        "Processing Bank Account Opening": 70,
        "Rejected by Accounts": 100,
        "Active Account": 100,
        "Inactive Account": 100,
    }

    # Single lightweight read instead of loading the full Onboard Employee document
    oe_values = frappe.db.get_value(
        "Onboard Employee",
        doc.onboard_employee,
        [
            "workflow_state",
            "bank_account",
            "bank_account_progress",
            "bank_account_docstatus",
            "bank_account_status",
            "account_name",
            "bank",
            "salary_mode",
        ],
        as_dict=True,
    )

    if not oe_values:
        return

    # Onboarding already passed/completed the Bank Account stage, nothing to update
    if oe_values.workflow_state in ONBOARDING_STATES_PAST_BANK_ACCOUNT:
        return

    new_values = {
        "bank_account": doc.name,
        "bank_account_progress": progress_wf_list.get(doc.workflow_state, oe_values.bank_account_progress),
        "bank_account_docstatus": 2 if doc.workflow_state == "Rejected by Accounts" else 1,
        "bank_account_status": doc.workflow_state,
        "account_name": doc.account_name,
        "bank": doc.bank,
    }

    advance = oe_values.workflow_state == "Duty Commencement" and oe_values.salary_mode == "Bank"

    # Nothing changed, avoid an unnecessary document load, save and version entry
    if not advance and all(oe_values.get(field) == value for field, value in new_values.items()):
        return

    oe = frappe.get_doc("Onboard Employee", doc.onboard_employee)
    oe.update(new_values)
    oe.save(ignore_permissions=True)

    # db_set, not a workflow save: "Open Bank Account" is allowed to Onboarding Officer
    # only, and this runs as whoever saved the Bank Account (e.g. a GR Operator via PACI).
    if advance:
        oe.db_set("workflow_state", "Bank Account")

def notify_payroll_officer(doc):
    try:
        payroll_officer = frappe.db.get_single_value("HR and Payroll Additional Settings", 'payroll_officer')
        if payroll_officer:
            add_assignment({
                    'doctype': doc.doctype,
                    'name': doc.name,
                    'assign_to': [payroll_officer],
                    'description': (_("The Following Bank Acccount needs to be processed. Kindly, proceed with the action. ").format(doc.name))
                })
        else:
            frappe.throw("Please add Payroll Officer in the HR and Payroll Additional Settings")
    except:
        frappe.log_error(message=frappe.get_traceback(), title="Error while sending notification of local transfer")


def send_roster_report():
    # Enqueue roster report generation to background
    frappe.enqueue(generate_roster_report, is_async=True, queue='long', is_scheduled_event=True)

def generate_roster_report(is_scheduled_event=False):
    """
    This method creates a monthly company wide roster Post and Employee report in a tabular format
    and sends it via email to users having role as 'Operations Manager'.

    Args:
        is_scheduled_event -> Boolean (Default True) If method is triggered from anywhere else than the scheduled event, Pass "False" to avoid email trigger check from "ONEFM General Setting"
    """
    start_date = cstr(getdate())
    end_date = add_to_date(start_date, days=30)

    # ---------------------- Roster Post Report -----------------------#
    post_report_table = """
    <table class="table table-bordered table-hover">
        <thead>
            <tr>
                <td><b>Date</b></td>
                <td><b>Active Posts</b></td>
                <td><b>Posts Off</b></td>
                <td><b>Posts Filled</b></td>
                <td><b>Posts Not Filled</b></td>
                <td><b>Result</b></td>
            </tr>
        </thead>
        <tbody>
    """

    for date in pd.date_range(start=start_date, end=end_date):
        active_posts = len(frappe.db.get_list("Post Schedule", {'post_status': 'Planned', 'date': date}, ["operations_role"]))
        posts_off = len(frappe.db.get_list("Post Schedule", {'post_status': 'Post Off', 'date': date}))

        posts_filled_count = 0
        posts_not_filled_count = 0

        operations_roles = frappe.db.get_list("Post Schedule", ["distinct operations_role", "post_abbrv"])
        for operations_role in operations_roles:
            # For each post type, get all post schedules and employee schedules assigned to the post type
            posts_count = len(frappe.db.get_list("Post Schedule", {'operations_role': operations_role.operations_role, 'date': date, 'post_status': 'Planned'}))
            posts_fill_count = len(frappe.db.get_list("Employee Schedule", {'operations_role': operations_role.operations_role, 'date': date, 'employee_availability': 'Working'}))

            # Compare count of post schedule vs employee schedule for the given post type, compute post filled/not filled count
            if posts_count == posts_fill_count:
                posts_filled_count += posts_fill_count
            elif posts_count > posts_fill_count:
                posts_filled_count += posts_fill_count
                posts_not_filled_count = posts_not_filled_count + (posts_count - posts_fill_count)

        result = "OK"
        if posts_not_filled_count > 0:
            result = "NOT OK"

        # Append row to post table
        post_report_table += """<tr><td>{current_date}</td>""".format(current_date=cstr(date).split(" ")[0])
        post_report_table += """<td>{active_posts}</td>""".format(active_posts=active_posts)
        post_report_table += """<td>{posts_off}</td>""".format(posts_off=posts_off)
        post_report_table += """<td>{posts_filled}</td>""".format(posts_filled=posts_fill_count)
        post_report_table += """<td>{posts_not_filled}</td>""".format(posts_not_filled=posts_not_filled_count)
        post_report_table += """<td>{result}</td></tr>""".format(result=result)

    post_report_table += """
        </tbody>
    </table>
    """

    # ------------------- Roster Employee Report -------------------#
    employee_report_table = """
    <table class="table table-bordered table-hover">
        <thead>
            <tr>
                <td><b>Date</b></td>
                <td><b>Active Employees</b></td>
                <td><b>Rostered</b></td>
                <td><b>Not Rostered</b></td>
                <td><b>Day offs</b></td>
                <td><b>Sick Leaves</b></td>
                <td><b>Annual Leaves</b></td>
                <td><b>Emergency Leaves</b></td>
                <td><b>Result</b></td>
            </tr>
        </thead>
        <tbody>
    """
    for date in pd.date_range(start=start_date, end=end_date):
        employee_list = get_active_employees(date)
        rostered_employees = get_working_employees(date)
        employees_on_day_off = get_day_off_employees(date)
        employees_on_sick_leave = get_sick_leave_employees(date)
        employees_on_annual_leave = get_annual_leave_employees(date)
        employees_on_emergency_leave = get_emergency_leave_employees(date)

        employee_not_rostered_count = 0

        for employee in employee_list:
            # If no employee schedule is found for an employee on the current date, increment not rostered count
            if not frappe.db.exists({'doctype': 'Employee Schedule', 'date': date, 'employee': employee.employee}):
                employee_not_rostered_count += 1

        result = "OK"
        if employee_not_rostered_count > 0:
            result = "NOT OK"

        # Append row to employee table
        employee_report_table += """<tr><td>{current_date}</td>""".format(current_date=cstr(date).split(" ")[0])
        employee_report_table += """<td>{employee_list}</td>""".format(employee_list=len(employee_list))
        employee_report_table += """<td>{rostered_employees}</td>""".format(rostered_employees=len(rostered_employees))
        employee_report_table += """<td>{employees_not_rostered_count}</td>""".format(employees_not_rostered_count=employee_not_rostered_count)
        employee_report_table += """<td>{employees_on_day_off}</td>""".format(employees_on_day_off=len(employees_on_day_off))
        employee_report_table += """<td>{employees_on_sick_leave}</td>""".format(employees_on_sick_leave=len(employees_on_sick_leave))
        employee_report_table += """<td>{employees_on_annual_leave}</td>""".format(employees_on_annual_leave=len(employees_on_annual_leave))
        employee_report_table += """<td>{employees_on_emergency_leave}</td>""".format(employees_on_emergency_leave=len(employees_on_emergency_leave))
        employee_report_table += """<td>{result}</td></tr>""".format(result=result)

    employee_report_table += """
        </tbody>
    </table>
    """

    recipients = []

    # get list of all entries having role as Operations Manager included
    parent_list = frappe.db.sql("""SELECT DISTINCT parent FROM `tabHas Role` WHERE role=%(role)s""",{'role': "Operations Manager"}, as_dict=1)

    for parent in parent_list:
        # Check if parent is an employee. If yes, append to recipients list
        if frappe.db.exists("Employee", {'user_id': parent.parent}):
            recipients.append(parent.parent)

    # Send Roster Post report email to Operations Managers
    post_report_subject = "Roster Post Report from {start_date} to {end_date}".format(start_date=start_date, end_date=end_date)
    sendemail(recipients= recipients, content=post_report_table, subject=post_report_subject, is_scheduler_email=is_scheduled_event)

    # Send Roster Employee report email to Operations Managers
    employee_report_subject = "Roster Employee Report from {start_date} to {end_date}".format(start_date=start_date, end_date=end_date)
    sendemail(recipients= recipients, content=employee_report_table, subject=employee_report_subject, is_scheduler_email=is_scheduled_event)



def get_active_employees(date):
        """ returns list of all active employees from where date of joining is greater than provided date """
        return frappe.db.get_list("Employee", {'status': 'Active', 'date_of_joining': ('<=', date)}, ["employee"])

def get_working_employees(date):
    """ returns list of employees who's employee availability status is 'working' for a given date """
    return frappe.db.get_list("Employee Schedule", {'date': date, 'employee_availability': 'Working'})

def get_day_off_employees(date):
    """ returns list of employees who's employee availability status is day off for a given date """
    return frappe.db.get_list("Employee Schedule", {'date': date, 'employee_availability': 'Day Off'})

def get_sick_leave_employees(date):
    """ returns list of employees who's employee availability status is sick leave for a given date """
    return frappe.db.get_list("Employee Schedule", {'date': date, 'employee_availability': 'Sick Leave'})

def get_annual_leave_employees(date):
    """ returns list of employees who's employee availability status is annual leave for a given date """
    return frappe.db.get_list("Employee Schedule", {'date': date, 'employee_availability': 'Annual Leave'})

def get_emergency_leave_employees(date):
    """ returns list of employees who's employee availability status is emergency leave for a given date """
    return frappe.db.get_list("Employee Schedule", {'date': date, 'employee_availability': 'Emergency Leave'})


@frappe.whitelist()
def create_additional_salary_for_overtime_request_for_head_office(doc,method):
    """
    Method called in `Hook.py` Employee Checkin

    Param:
    -------
    checkout record
    method: `on_update`

    Returns:
    --------
    create Addiitonal Salary for Overtime request (OT request)

    Explicit Explanation:
    ----------------------
    Method is covering two cases:
    case1: Employee has OT request within a working day. The system will check the check-out time and accepted the OT request to create an additional salary.
    case2: Employee has OT request within a day off. The system will check both check-in and checkout and accepted OT request to create additional salary and update employee schedule record.
    """
    # Define the `overtime_request_type` `employee_availability` `roster_type` `week_days` values
    overtime_request_type = "Head Office"
    employee_availability = ["Day Off","Working"]
    roster_type = ["Over-Time", "Basic"]
    week_days = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


    # Fetch payroll details from HR and Payroll Additional Settings
    overtime_component = frappe.db.get_single_value("HR and Payroll Additional Settings", 'overtime_additional_salary_component')
    working_day_overtime_rate = frappe.db.get_single_value("HR and Payroll Additional Settings", 'working_day_overtime_rate')
    day_off_overtime_rate = frappe.db.get_single_value("HR and Payroll Additional Settings", 'day_off_overtime_rate')
    public_holiday_overtime_rate = frappe.db.get_single_value("HR and Payroll Additional Settings", 'public_holiday_overtime_rate')

    if doc.log_type == "OUT" and frappe.db.exists("Overtime Request",{'employee':doc.employee, 'request_type':overtime_request_type, 'date':getdate(doc.time), 'status':"Accepted"}):
        check_out_time = get_time(doc.time)
        check_out_date = getdate(doc.time)
        overtime_doc = frappe.get_doc("Overtime Request",{'employee':doc.employee, 'request_type':overtime_request_type, 'date':check_out_date, 'status':"Accepted"})
        basic_salary, employee_holiday_list = frappe.db.get_value("Employee",{'name':doc.employee},['one_fm_basic_salary', 'holiday_list'])
        shift_duration = frappe.db.get_value("Operations Shift", doc.operations_shift,['duration'])

        # Pass last parameter as "False" to get weekly off days
        holidays_weekly_off = get_holidays_for_employee(doc.employee, check_out_date, check_out_date, False, False)

        # Pass last paramter as "True" to get non weekly off days, ie, public/additional holidays
        holidays_public_holiday = get_holidays_for_employee(doc.employee, check_out_date, check_out_date, False, True)

        # Check if Employee in a Day OFF
        if frappe.db.exists("Employee Schedule",{'employee':doc.employee, 'date':check_out_date, 'employee_availability':employee_availability[0]}):
            # Get checkin_time for the employee in the same day of OT request
            checkin_datetime = frappe.db.get_value("Employee Checkin",{'employee':doc.employee, 'log_type':"IN"}, ['time'])
            if checkin_datetime:
                if is_checkin_record_available(check_out_date, check_out_time, checkin_datetime, overtime_doc.start_time, overtime_doc.end_time):
                    if basic_salary and shift_duration:
                        if overtime_doc.overtime_hours and not frappe.db.exists("Additional Salary",{'employee':doc.employee, 'payroll_date':getdate(), 'salary_component':overtime_component}):

                            # Check if dayoff is not public holiday
                            if employee_holiday_list:
                                if len(holidays_weekly_off) > 0 and holidays_weekly_off[0].description in week_days:

                                    if day_off_overtime_rate > 0:
                                        hourly_wage = rounded(rounded(flt(basic_salary)/30, 3) / shift_duration, 3)
                                        overtime_amount = rounded(flt(overtime_doc.overtime_hours) * hourly_wage * day_off_overtime_rate,3) # Overtime = `overtime_hours` * day_off_overtime_rate * hourly_wage

                                        create_additional_salary_for_ot(doc.employee, overtime_amount, overtime_component)

                                        update_employee_schedule(frappe.get_doc("Employee Schedule",{'employee':doc.employee, 'date':check_out_date, 'employee_availability':employee_availability[0]}),employee_availability[1],roster_type[0])
                                    else:
                                        frappe.throw(_("No Day Off overtime rate set in HR and Payroll Additional Settings."))

                                # Check if the day off is public holiday
                                elif len(holidays_public_holiday) > 0:

                                    if public_holiday_overtime_rate > 0:
                                        hourly_wage = rounded(rounded(flt(basic_salary)/30, 3) / shift_duration, 3)
                                        overtime_amount = rounded(flt(overtime_doc.overtime_hours) * hourly_wage * public_holiday_overtime_rate,3) # Overtime = `overtime_hours` * public_holiday_overtime_rate * hourly_wage

                                        create_additional_salary_for_ot(doc.employee, overtime_amount, overtime_component)

                                        update_employee_schedule(frappe.get_doc("Employee Schedule",{'employee':doc.employee, 'date':check_out_date, 'employee_availability':employee_availability[0]}),employee_availability[1],roster_type[0])
                                    else:
                                        frappe.throw(_("No Public Holiday overtime rate set in HR and Payroll Additional Settings."))

                    if not basic_salary:
                        frappe.throw("Please Define The Basic Salary for {employee} to Create Overtime Allowance".format(employee=doc.employee))

        # Check if Employee in a Working day
        if frappe.db.exists("Employee Schedule",{'employee':doc.employee, 'date':check_out_date, 'employee_availability':employee_availability[1]}):

            if cstr(check_out_time) >= cstr(overtime_doc.end_time):# Check-out time is equal or after the requested time.

                if basic_salary and shift_duration:
                    if overtime_doc.overtime_hours and not frappe.db.exists("Additional Salary",{'employee':doc.employee, 'payroll_date':getdate(), 'salary_component':overtime_component}):
                        if working_day_overtime_rate > 0:
                            hourly_wage = rounded(rounded(flt(basic_salary)/30, 3) / shift_duration, 3)
                            overtime_amount = rounded(flt(overtime_doc.overtime_hours) * hourly_wage * working_day_overtime_rate ,3) # Overtime = `overtime_hours` * working_day_overtime_rate * hourly_wage
                            create_additional_salary(doc.employee, overtime_amount, overtime_component)
                        else:
                            frappe.throw(_("No Working day overtime rate set in HR and Payroll Additional Settings."))

                if not basic_salary:
                    frappe.throw("Please Define The Basic Salary for {employee} to Create Overtime Allowance".format(employee=doc.employee))

# The method checks the availability of check-in records for Head Office employees during their Day Off
# and verifies both the check-in and checkout time with the requested time in the Overtime request (OT request)
def is_checkin_record_available(check_out_date, check_out_time, checkin_datetime, start_time, end_time):
    """
    Param:
    -------
    check_out_date (eg: 2021-11-11)
    check_out_time (eg: 11:00:00)
    checkin_datetime (eg: 2021-11-11 11:00:00)
    start_time (eg: 10:00:00) - `start_time` mentioned in the overtime request
    end_time (eg: 11:00:00) - `end_time` mentioned in the overtime request

    Returns:
    --------
     boolean (True or False)

    The method verifies the check-in and checkout time to be within the start and end time in the overtime request
    """
    checkin_date = getdate(checkin_datetime)
    checkin_time = get_time(checkin_datetime)
    if checkin_date == check_out_date:
        if cstr(checkin_time) <= cstr(start_time) and cstr(check_out_time) >= cstr(end_time):
            return True
    else:
        return False

# The Method is updating Employee Schedule data for `employee_availability` and `roster_type`
def update_employee_schedule(employee_schedule_doc,employee_availability,roster_type):
    """
    Param:
    ------
    Employee Schedule doctype
    employee_availability: (eg: Working)
    roster_type: (eg: Over-Time)
    """
    employee_schedule_doc.employee_availability = employee_availability #Working
    employee_schedule_doc.roster_type = roster_type #  "Over-Time"
    employee_schedule_doc.save(ignore_permissions=True)

# Create Additional Salary For employee and set the overtime allowance for them and the OT amount

def create_additional_salary_for_ot(employee, amount, overtime_component):

	"""
    Param:
    ------
    Employee & overtime amount & overtime_component

    overtime_component: (eg :"Overtime Allowance")
    """
	additional_salary = frappe.new_doc("Additional Salary")
	additional_salary.employee = employee
	additional_salary.salary_component = overtime_component
	additional_salary.amount = amount
	additional_salary.payroll_date = getdate()
	additional_salary.company = erpnext.get_default_company()
	additional_salary.overwrite_salary_structure_amount = 1
	additional_salary.notes = "Overtime Earning"
	additional_salary.insert()
	additional_salary.submit()

def response(message, data, success, status_code):
     # Function to create response to the API. It generates json with message, success, data object and the status code.
     frappe.local.response["message"] = message
     frappe.local.response["success"] = success
     frappe.local.response["data_obj"] = data
     frappe.local.response["http_status_code"] = status_code
     return

import hashlib
import math, random

@frappe.whitelist()
def send_verification_code(doctype, document_name):
    """ This method sends a one time verification code to the user's email address.
        Upon sending the code to the user, it saves this data in cache.
        Data stored in cache is of key-value pair with a timeout of 300s set to it.
        Cache data is as follows:
            key: md5 hash of user email address, doctype, document
            value: md5 hash of user email address, doctype, document and verification code generated.

    Args:
        doctype (str): Name of the DocType.
        document_name (str): Name of the document of the DocType.

    """
    try:
        verification_code = generate_code()
        employee_user_email = frappe.session.user
        subject = _("Verification code for {doctype}.".format(doctype=doctype))

        message = """Dear user,<br><br>
            An attempt was made to use your signature in {doctype}: {document}.<br><br>
            To use your signature, use the verification code: <b>{verification_code}</b>.<br><br>
            If this was not you, ignore this email.<br>
            """.format(doctype=doctype, document=document_name, verification_code=verification_code)
        header = [_('Verfication Code'), 'blue']
        # send_priority 2: the user is waiting on this code to finish signing.
        sendemail([employee_user_email], subject=subject, header=header,message=message, reference_doctype=doctype, reference_name=document_name, send_priority=2)

        cache_key = hashlib.md5((employee_user_email + doctype + document_name).encode('utf-8')).hexdigest()
        cache_value = hashlib.md5((employee_user_email + doctype + document_name + str(verification_code)).encode('utf-8')).hexdigest()

        frappe.cache().set(cache_key, cache_value)
        frappe.cache().expire(cache_key, 300)

    except Exception as e:
        frappe.throw(e)

@frappe.whitelist()
def verify_verification_code(doctype, document_name, verification_code):
    """This method verfies the user verification code by fetching the originally sent code by the system from cache.

    Args:
        doctype (str): Name of the DocType.
        document_name (str): Name of the document of the DocType.
        verification_code (int): User verification code

    Returns:
        boolean: True/False upon verification code being verified.
    """
    try:
        employee_user_email = frappe.session.user
        cache_search_key = hashlib.md5((employee_user_email + doctype + document_name).encode('utf-8')).hexdigest()
        verification_hash = hashlib.md5((employee_user_email + doctype + document_name + str(verification_code)).encode('utf-8')).hexdigest()

        if not frappe.cache().get(cache_search_key):
            return False

        if verification_hash != frappe.cache().get(cache_search_key).decode('utf-8'):
            return False

        frappe.cache().delete(cache_search_key)

        return True

    except Exception as e:
        frappe.throw(e)

def generate_code():
    """This method generates a random non-zero 6 digit number.

    Returns:
        int: random 6 digit number.
    """
    digits = "123456789"
    code = ""
    for i in range(6) :
        code += digits[math.floor(random.random() * 9)]
    return code

@frappe.whitelist()
def fetch_employee_signature(user_id):
    return frappe.get_value("Employee", {"user_id":user_id},["employee_signature"])

@frappe.whitelist()
def get_issue_type_in_department(doctype, txt, searchfield, start, page_len, filters):
    query = """SELECT name FROM `tabIssue Type` WHERE name LIKE %(txt)s"""
    if filters.get('department'):
        query = """
            select
                issue_types.issue_type
            from
                `tabDepartment` department, `tabDepartment Issue Type` issue_types
            where
                issue_types.parent=department.name and department.name=%(department)s
                    and issue_types.issue_type like %(txt)s
        """
    return frappe.db.sql(query,
        {
            'department': filters.get("department"),
            'start': start,
            'page_len': page_len,
            'txt': "%%%s%%" % txt
        }
    )

def notify_on_close(doc, method):
    '''
        This Method is used to notify the issuer, when the issue is closed.
    '''

    if doc.status == "Closed":
        #Form Subject and Message
        subject = """Your Issue {docname} has been closed!""".format(docname=doc.name)
        user_full_name = doc.raised_by
        # Check if the user exists in the ERP
        user_exists = frappe.db.exists('User', {'email': doc.raised_by})
        if user_exists:
            '''
                Check if the user is active in the ERP,
                If the user is not active, then not send the notification to the issue raiser.
            '''
            user_enabled = frappe.db.get_value("User", user_exists, "enabled")
            if not user_enabled:
                frappe.msgprint(_("The issue raiser {0} is not an active user in the ERP!".format(doc.raised_by)), "Not send notification to the issue raiser")
                return
            user_full_name = frappe.db.get_value('User', {'email': doc.raised_by}, 'full_name')

        msg_html = """
            Hello {user},<br/>
            Your issue <a href={url}>{issue_id}</a> has been closed. If you are still experiencing
            the issue you may reply back to this email and we will do our best to help.
            <br/><br/><br/>
            <b>Issue Subject:</b> {subject}<br/>
        """
        msg = msg_html.format(user = user_full_name, issue_id = doc.name, url= doc.get_url(), subject=doc.subject)

        if doc.description and strip_html(doc.description):
            # striphtml is used to get data without html tags, text editor will have a Defualt html <div class="ql-editor read-mode"><p><br></p></div>
            msg += f"""<b>Issue Description:</b><br/>{doc.description}"""

        sendemail( recipients= doc.raised_by, content=msg, subject=subject, is_external_mail=True)


def assign_issue(doc, method):
    '''
        This Method is used to assign issue.
        args:
            doc: object of Issue
        called from hooks doc events
    '''
    if doc.department:
        assign_issue_to_department_issue_responder(doc.name, doc.department)

def assign_issue_to_department_issue_responder(issue, department):
    '''
        This Method is used to assign issue to the Issue Responer in mentioned in the department.
        args:
            issue: name valuse of Issue(Example: ISS-2021-00001)
            department: name value of Department(Example: IT - ONEFM)
        Method will check if `issue responder role` is mentioned in department,
        if yes then get the users having that role and assign the issue to the users
    '''
    department_issue_responder = get_department_issue_responder(department)
    if department_issue_responder and len(department_issue_responder) > 0:
        for issue_responder in department_issue_responder:
            try:
                assign_to.add({
                    'assign_to': [issue_responder],
                    'doctype': 'Issue',
                    'name': issue,
                    'description': (_('The Issue {0} is assigned').format(issue)),
                    'notify': 0
                })
            except assign_to.DuplicateToDoError:
                pass

def get_department_issue_responder(department):
    '''
        This Method is used to get all issue responder users in department.
        args:
            department: name value of Department(Example: IT - ONEFM)
        Method will check if `issue responder role` is mentioned in department,
        if yes then grab the users having that role.
    '''
    issue_responder_role = frappe.db.get_value('Department', department, 'issue_responder_role')
    if issue_responder_role:
        return get_user_list_by_role(issue_responder_role)
    return False

@frappe.whitelist()
def set_my_issue_filters():
    filters = '[["Issue","_assign","like","'+frappe.session.user+'",false],["Issue","status","=","Open"]]'
    set_user_filters_for_doctype_list_view(frappe.session.user, 'Issue', 'Assign to Me', filters)
    filters = '[["Issue","raised_by","=","'+frappe.session.user+'",false]]'
    set_user_filters_for_doctype_list_view(frappe.session.user, 'Issue', 'My Issues', filters)
    if frappe.db.exists('Employee', {"user_id": frappe.session.user}):
        department = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, ["department"])
        if department and frappe.db.get_value('Department', department, 'issue_responder_role'):
            filters = '[["Issue","department","=","'+department+'",false]]'
            set_user_filters_for_doctype_list_view(frappe.session.user, 'Issue', 'Department Issues', filters)

def set_user_filters_for_doctype_list_view(user, doctype, filter_name, filters):
    '''
        This Method is used to save user filters for doctype list view.
        args:
            user: name value of User(Example: user1@abc.com)
            doctype: name value of DocType(Example: Issue)
            filter_name: text value
            filters: filter value
        Method will check if List Filter exists for `For User, Reference Doctype and Filter Name`,
        if no then create List Filter
    '''
    if not frappe.db.exists('List Filter', {'for_user': user, 'reference_doctype': doctype, 'filter_name': filter_name}):
        list_filter = frappe.new_doc('List Filter')
        list_filter.filter_name = filter_name
        list_filter.for_user = user
        list_filter.reference_doctype = doctype
        list_filter.filters = filters
        list_filter.save(ignore_permissions=True)

@frappe.whitelist()
def get_issue_permission_query_conditions(user):
    """
        Method used to set the permission to get the list of docs (Example: list view query)
        Called from the permission_query_conditions of hooks for the DocType Issue
        args:
            user: name of User object or current user
        return conditions query
    """
    if not user: user = frappe.session.user
    # Fetch all the roles associated with the current user
    user_roles = frappe.get_roles(user)
    # If Support Team role is in user roles or user is Administrator, then user permitted
    if user == "Administrator" or 'Support Team' in user_roles:
        return None
    # Defualt query conditions: issue is raised by or assigned to the current user
    conditions = """(`tabIssue`.raised_by = '{user}' or `tabIssue`._assign like '%{user}%')""".format(user = user)
    if frappe.db.exists('Employee', {"user_id": user}):
        department = frappe.db.get_value("Employee", {"user_id": user}, ["department"])
        if department:
            """
                If department exists, then fetch the department issue responder role
                If Department Issue Responder Role is in user roles,
                 then condition will be added with department filter
            """
            department_issue_responder_role = frappe.db.get_value('Department', department, 'issue_responder_role')
            if department_issue_responder_role in user_roles:
                # Query conditions filter will be raised by or assigned to the current user or department is same in the Issue
                conditions = """(`tabIssue`.raised_by = '{user}' or `tabIssue`._assign like '%{user}%' or `tabIssue`.department = '{department}')"""\
                .format(user = user, department = department)
    return conditions

def has_permission_to_issue(doc, user=None):
    """
        Method used to set the permission to view / edit the document
        Called from the has_permission of hooks for the DocType Issue
        args:
            doc: Object of Issue
            user: name of User object
        return True or False with respect to the conditions
    """
    user = user or frappe.session.user
    # Fetch all the roles associated with the current user
    user_roles = frappe.get_roles(user)
    # Fetch the department assigned to the employee linked with the ERPNext user
    department = frappe.db.get_value("Employee", {"user_id": user}, ["department"])
    has_permission = False
    """
        If department exists, then fetch the department issue responder role
        If Department Issue Responder Role is in user roles, then user permitted to the doc
    """
    if department:
        department_issue_responder_role = frappe.db.get_value('Department', department, 'issue_responder_role')
        if department_issue_responder_role in user_roles:
            has_permission = True
    # If Support Team role is in user roles or user is Administrator, then user permitted to the doc
    if frappe.session.user == "Administrator" or 'Support Team' in user_roles:
        has_permission = True
    # If the issue is assigned to the current user, then user permitted to the doc
    try:
        if doc._assign and user in doc._assign:
            has_permission = True
    except Exception as e:
        pass
    # If the issue owner or the issue is raised by the current user, then user permitted to the doc
    if doc.owner==user or doc.raised_by==user:
        has_permission = True
    return has_permission

def notify_issue_responder_or_assignee_on_comment_in_issue(doc, method):
    """
        Method used to notify issue responder on comment in issue
        args:
            doc: Object of Comment
    """
    if doc.reference_doctype == "Issue" and doc.reference_name:
        issue = frappe.get_doc(doc.reference_doctype, doc.reference_name)
        department_issue_responder = False

        if issue.department:
            department_issue_responder = get_department_issue_responder(issue.department)
        if department_issue_responder and len(department_issue_responder) > 0:
            create_notification_log_for_issue_comments(department_issue_responder, issue, doc)
        else:
            try:
                if issue._assign:
                    create_notification_log_for_issue_comments(json.loads(issue._assign), issue, doc)
            except Exception as e:
                pass

def create_notification_log_for_issue_comments(users, issue, comment):
	"""
		Method used to create notification log from the issue commnets
		args:
			users: list of recipients
			issue: Object of Issue
			comment: Object of Comment
	"""
	title = get_title("Issue", issue.name)
	subject = _("New comment on {0}".format(get_title_html(title)))
	notification_message = _('''Comment: <br/>{0}'''.format(comment.content))

	# Remove commenter from the notification
	if comment.comment_email and comment.comment_email in users:
		users.remove(comment.comment_email)

	"""
		Extracts mentions to remove from notification log recipients,
		since mentions will be notified by frappe core
	"""
	mentions = extract_mentions(comment.content)
	if mentions and len(mentions) > 0:
		for mention in mentions:
			if mention in users:
				users.remove(mention)

	if users and len(users) > 0:
		create_notification_log(subject, notification_message, users, issue)

def set_expire_magic_link(reference_doctype, reference_docname, link_for):
    """
        Method used to Set expire magic link
        based on the reference_doctype, reference_docname and link_for values
        args:
            reference_doctype: DocType name (Example: 'Job Applicant')
            reference_docname: Data (Example: 'HR-APP-2022-00286')
            link_for: Data (Example: Career History)
    """
    magic_link = frappe.db.exists('Magic Link', {'reference_doctype': reference_doctype,
        'reference_docname': reference_docname, 'link_for': link_for, 'expired': False})
    if magic_link:
        frappe.db.set_value('Magic Link', magic_link, {'expired': True, "expired_on": now_datetime()})
        expired_field = "applicant_doc_ml_expired"
        if link_for == "Career History":
            expired_field = "career_history_ml_expired"
        frappe.db.set_value(reference_doctype, reference_docname, expired_field, True)

def expire_magic_link(reference_doctype, reference_docname, link_for):
    """
        Method used to expire magic link
        based on the reference_doctype, reference_docname and link_for values
        args:
            reference_doctype: DocType name (Example: 'Job Applicant')
            reference_docname: Data (Example: 'HR-APP-2022-00286')
            link_for: Data (Example: Career History)
    """
    magic_link = frappe.db.exists('Magic Link', {'reference_doctype': reference_doctype,
        'reference_docname': reference_docname, 'link_for': link_for, 'expired': False})
    if magic_link:
        frappe.db.set_value('Magic Link', magic_link, {'expired': True, "expired_on": now_datetime()})

def check_path(path):
    return os.path.isdir(path)

def create_path(path):
    os.mkdir(path)


def get_users_next_action_data(transitions, doc, recipients):
	user_data_map = {}
	for transition in transitions:
		for user in recipients:
			if not user_data_map.get(user):
				user_data_map[user] = frappe._dict(
					{
						"possible_actions": [],
						"email": user,
					}
				)

			user_data_map[user].get("possible_actions").append(
				frappe._dict(
					{
						"action_name": transition.action,
						"action_link": get_confirm_workflow_action_url(doc,transition.action, user),
					}
				)
			)
	return user_data_map

# def override_frappe_send_workflow_action_email(doc, transitions):
#     users_data = _get_users_next_action_data(transitions, doc)
#     recipients = []
#     for d in users_data:
#         if (type(d)==str or type(d)==dict):
#             recipients.append(d)
#         else:
#             recipients.append(d.get("email"))
#     if recipients:
#         send_workflow_action_email(doc, recipients)

@frappe.whitelist()
def send_workflow_action_email(doc, recipients):
    frappe.enqueue(queue_send_workflow_action_email, doc=doc, recipients=recipients)

def queue_send_workflow_action_email(doc, recipients):
    if recipients and (type(recipients)!=list):
        recipients = [recipients]

    workflow = get_workflow_name(doc.get("doctype"))
    next_possible_transitions = get_next_possible_transitions(
        workflow, get_doc_workflow_state(doc), doc
    )
    user_data_map = get_users_next_action_data(next_possible_transitions, doc, recipients)

    common_args = get_common_email_args(doc)
    common_args.pop('attachments')
    mandatory_field, labels = get_mandatory_fields(doc)
    message = common_args.pop("message", None)
    subject = f"Workflow Action on {_(doc.doctype)} - {_(doc.workflow_state)}"
    pdf_link = get_url_to_form(doc.get("doctype"), doc.name)
    if not list(user_data_map.values()):
        email_args = {
            "recipients": recipients,
            "args": {
                "message": message,
                "doc_link": frappe.utils.get_url(doc.get_url()),
                "workflow_state": doc.workflow_state,
                "mandatory_field": mandatory_field,
                "field_labels": labels
            },
            "reference_name": doc.name,
            "reference_doctype": doc.doctype,
        }
        email_args.update(common_args)
        email_args['subject'] = subject
        frappe.enqueue(method=sendemail, queue="short", **email_args)
    else:
        for d in [i for i in list(user_data_map.values()) if i.get('email') in recipients]:
            email_args = {
                "recipients": recipients,
                "args": {
                    "actions": list(deduplicate_actions(d.get("possible_actions"))),
                    "message": message,
                    "pdf_link": pdf_link,
                    "doc_link": frappe.utils.get_url(doc.get_url()),
                    "workflow_state": doc.workflow_state,
                    "mandatory_field":mandatory_field,
                    "field_labels": labels
                },
                "reference_name": doc.name,
                "reference_doctype": doc.doctype,
            }
            email_args.update(common_args)
            email_args['subject'] = subject
        frappe.enqueue(method=sendemail, queue="short", **email_args)

def workflow_approve_reject(doc, recipients=None,message= None):
    if not recipients:
        recipients = [doc.owner]
    if not message:
        message = f"Your {doc.doctype} {doc.name} has been {doc.workflow_state}"
    email_args = {
        "subject": f"{doc.doctype} - {doc.workflow_state}",
        "recipients": recipients,
        "reference_name": doc.name,
        "reference_doctype": doc.doctype,
        "message": message
    }
    frappe.enqueue(method=sendemail, queue="short", **email_args)

@frappe.whitelist()
def get_mandatory_fields(doc_obj):
	mandatory_fields, employee_fields, labels = get_doctype_mandatory_fields(doc_obj.doctype)

	doc = {key: value for key, value in vars(doc_obj).items() if key in mandatory_fields}
	if doc:
		for employee_field in employee_fields:
			if doc[employee_field]:
				employee_details = frappe.get_value('Employee', doc[employee_field], ['employee_name', 'employee_id'], as_dict=True)
				if employee_details.employee_name and  employee_details.employee_id:
					doc[employee_field] += ' : ' + ' - '.join([employee_details.employee_name, employee_details.employee_id])
		return doc, labels
	return {}, {}

def get_doctype_mandatory_fields(doctype):
	meta = frappe.get_meta(doctype)
	mandatory_fields = []
	labels = {}
	employee_fields = []
	for d in meta.get("fields", {"reqd": 1, "fieldtype": ["!=", "Table"], "fieldname": ["not in", ["naming_series", "title"]]}):
		mandatory_fields.append(d.fieldname)
		labels[d.fieldname] = d.label
		if d.fieldtype == "Link" and d.options=="Employee":
			employee_fields.append(d.fieldname)

	if not employee_fields:
		for link_field in meta.get_link_fields():
			if link_field.options == 'Employee':
				employee_fields.append(link_field.fieldname)
				mandatory_fields.append(link_field.fieldname)
				labels[link_field.fieldname] = link_field.label

	if not mandatory_fields:
		mandatory_fields = ['name']
		labels['name'] = 'Document Name'

	return mandatory_fields, employee_fields, labels

@frappe.whitelist()
def create_message_with_details(message, mandatory_field, labels):
    if mandatory_field and labels:
        message += """The details of the request are as follows:
                    <br>
                    <table cellpadding="0" cellspacing="0" border="1" style="border-collapse: collapse;">
                        <thead>
                            <tr>
                                <th style="padding: 10px; text-align: left; background-color: #f2f2f2;">Label</th>
                                <th style="padding: 10px; text-align: left; background-color: #f2f2f2;">Value</th>
                            </tr>
                        </thead>
                    <tbody>
                    """
        for m in mandatory_field:
            message += f"""<tr>
                        <td style="padding: 10px;">{ labels[m] }</td>
                        <td style="padding: 10px;">{ mandatory_field[m] }</td>
                        </tr>
                        """

        message += """
                </tbody>
                </table>"""
    return message

@frappe.whitelist()
def notify_live_user(company, message, users=False):
	'''
		A method to send live notification to all or 20 number of live users
		args:
			company: the name of comapny to update last notification details to the company record
			message: notification message content
			users: list of users (optional), leave blank to send notification to all the live users
	'''

	if 'System Manager' in frappe.get_roles(frappe.session.user):
		event = 'eval_js'
		publish_message = "frappe.msgprint({message: '"+message+"', indicator: 'blue', 'title': 'Alert!'})"
		last_notified = "All"

		if isinstance(users, string_types):
			users = json.loads(users)
		if users:
			last_notified =  ', '.join(['{}'.format(user) for user in users])
			if len(users) <= 20:
				for user in users:
					frappe.publish_realtime(event=event, message=publish_message, user=user)
			else:
				frappe.throw(__("You can send live notification to all or less than 21 users!"))
		else:
			frappe.publish_realtime(event=event, message=publish_message)

		frappe.db.set_value("Company", company, "last_notification_send_on", now_datetime())
		frappe.db.set_value("Company", company, "last_notification_send_by", frappe.session.user)
		frappe.db.set_value("Company", company, "last_notification_message", message)
		frappe.db.set_value("Company", company, "last_notified", last_notified)
	else:
		frappe.throw(__("System Manger can only send the notification!!"))

# this is used to map weekday starting from sundat to saturday
# in get week start and end date based on entered date string value
week_day_map = {
    0: 1, 1:2, 2:3, 3:4, 4:5, 5:6, 6:0
}
def get_week_start_end(date_str):
    dt = datetime.strptime(str(date_str), '%Y-%m-%d')
    start = dt - timedelta(days=week_day_map[dt.weekday()])
    end = start + timedelta(days=6)
    return frappe._dict({'start': str(getdate(start)), 'end': str(getdate(end))})

def get_month_start_end(date_str):
    cur_date = datetime.strptime(str(date_str), '%Y-%m-%d')
    start = cur_date.replace(day=1)
    _end = cur_date.replace(day=28) + timedelta(days=4)
    end = _end - timedelta(days=_end.day)
    return frappe._dict({'start': str(start.date()), 'end': str(end.date())})

def get_payroll_cycle(filters={}):
    if not filters:
        filters = frappe._dict({})
    if not filters.year:
        filters.year = datetime.today().date().year
    if not filters.month:
        filters.month = datetime.today().date().month

    settings = frappe.get_doc("HR and Payroll Additional Settings")
    payroll_cycle = {}
    for row in settings.project_payroll_cycle:
        if row.payroll_start_day == 'Month Start':
            row.payroll_start_day = 1
        payroll_cycle[row.project] = {
            'start_date':f'{filters.year}-{filters.month}-{row.payroll_start_day}',
            'end_date':add_days(add_months(f'{filters.year}-{filters.month}-{row.payroll_start_day}', 1), -1)
        }
    ## get other projects
    projects = frappe.db.sql("""
        SELECT project FROM `tabEmployee`
            WHERE
        shift_working=1 and status='Active'
            GROUP BY project
    """, as_dict=1)

    default_payroll_cycle = settings.default_payroll_start_day
    if default_payroll_cycle in ['', 'Month Start']:
        default_payroll_cycle = 1
    _date =  {
        'start_date':f'{filters.year}-{filters.month}-{default_payroll_cycle}',
        'end_date':add_days(add_months(f'{filters.year}-{filters.month}-{default_payroll_cycle}', 1), -1)
    }
    for p in projects:
        if not payroll_cycle.get(p.project) and p.project != None:
            payroll_cycle[p.project] = _date
    return payroll_cycle



def mark_attendance(
	employee,
	attendance_date,
	status,
	shift=None,
	leave_type=None,
	ignore_validate=False,
	late_entry=False,
	early_exit=False,
):
    from hrms.hr.doctype.attendance.attendance import get_duplicate_attendance_record, get_overlapping_shift_attendance
    if get_duplicate_attendance_record(employee, attendance_date, shift):
        return
    if get_overlapping_shift_attendance(employee, attendance_date, shift):
        return
    company = frappe.db.get_value("Employee", employee, "company")
    employee_availability = frappe.db.get_value("Employee Schedule", {"employee": employee, "date":attendance_date}, "employee_availability")
    attendance = frappe.get_doc(
        {
            "doctype": "Attendance",
            "employee": employee,
            "attendance_date": attendance_date,
            "status": "Day Off" if employee_availability == "Day Off" else status,
            "company": company,
            "shift": shift,
            "leave_type": leave_type,
            "late_entry": late_entry,
            "early_exit": early_exit,
        }
    )
    attendance.flags.ignore_validate = ignore_validate
    attendance.insert()
    attendance.submit()
    return attendance



def get_db_config():
    host = frappe.conf.db_host or 'localhost'
    return frappe._dict({
        'host':host, 'user':frappe.conf.db_name, 'passwd': frappe.conf.db_password
    })

def query_db_list(query_list, commit=False):
    try:
        credentials = get_db_config()
        connection = pymysql.connect(
            host=credentials.host,
            user=credentials.user,
            password=credentials.passwd,
            database=credentials.user,
            cursorclass=pymysql.cursors.DictCursor
        )

        result = None
        with connection:
            connection.autocommit(True)
            with connection.cursor() as cursor:
                for i in query_list:
                    cursor.execute(i)
            if commit:connection.commit()

        return frappe._dict({'error':False, 'data':result})
    except Exception as e:
        return frappe._dict({'error':True, 'msg':str(e), 'data':result})



def get_holiday_today(curr_date):
	start_date = getdate(curr_date).replace(day=1, month=1)
	end_date = getdate(start_date).replace(day=31, month=12)

	holidays = frappe.db.sql(f"""
		SELECT h.parent as holiday, h.holiday_date, h.description FROM `tabHoliday` h
		JOIN `tabHoliday List` hl ON hl.name=h.parent
		WHERE hl.from_date='{start_date}' AND hl.to_date='{end_date}' AND h.holiday_date= '{curr_date}' """, as_dict=1)

	holiday_dict = {}
	for i in holidays:
		if(holiday_dict.get(i.holiday)):
			holiday_dict[i.holiday] = {**holiday_dict[i.holiday], **{str(i.holiday_date):i.description}}
		else:
			holiday_dict[i.holiday] = {str(i.holiday_date):i.description}

	return holiday_dict

def get_domain():
    try:
        return frappe.utils.get_url().split('://')[1]
    except:
        return ''

def production_domain():
    return frappe.db.get_single_value("ONEFM General Setting", "is_production")

def is_scheduler_emails_enabled():
    return frappe.db.get_single_value("ONEFM General Setting", "enable_scheduler_event_emails")

def check_employee_attendance_dependents(employee):
    """
        This method checks if employee have Checkin/out, shift request
        shift permission, attendance request, leave application, day off
        or holiday
    """

def get_today_leaves(cur_date):
    return [i.employee for i in frappe.db.sql(f"""
        SELECT name, employee FROM `tabLeave Application`
        WHERE status='Approved'
        AND '{cur_date}' BETWEEN from_date AND to_date;
    """, as_dict=1)]

@frappe.whitelist()
def get_employee_site_supervisor_user(employee):
    site_supervisor = get_employee_site_supervisor(employee)
    if site_supervisor:
        return frappe.db.get_value("Employee", site_supervisor, "user_id")
    return None

@frappe.whitelist()
def get_employee_site_supervisor(employee):
    employee_field_list = ["user_id", "reports_to", "shift", "site", "shift_working", "employee_name"]
    employee_data = frappe.db.get_value('Employee', employee, employee_field_list, as_dict=1)
    if employee_data.site:
        site_supervisor = frappe.db.get_value('Operations Site', employee_data.site, 'site_supervisor')
        return site_supervisor
    return None

@frappe.whitelist()
def get_approver_user(employee, skip_shift_supervisor=False, date=False):
    approver = get_approver(employee, skip_shift_supervisor=skip_shift_supervisor, date=date)
    if approver:
        return frappe.db.get_value("Employee", approver, "user_id")
    return None

def get_project_manager_user(employee):
    """Return the User of the project manager on the employee's current project."""
    project = frappe.db.get_value("Employee", employee, "project")
    pm_employee = frappe.db.get_value("Project", project, "project_manager") if project else None
    if pm_employee:
        return frappe.db.get_value("Employee", pm_employee, "user_id")
    return None

@frappe.whitelist()
def get_approver(employee, skip_shift_supervisor=False, date=False):
    '''
        Method to get the line manager employee of an employee with the priority
        args:
            employee: name of Employee object
            date: date in which the shift supervisor working
        return: employee eference of the line manager or None
    '''

    if not frappe.db.exists("Employee", {'name':employee}):
        frappe.throw(f"Employee {employee} does not exists")

    employee_field_list = ["user_id", "reports_to", "shift", "site", "shift_working", "employee_name"]
    employee_data = frappe.db.get_value('Employee', employee, employee_field_list, as_dict=1)

    line_manager = employee_data.reports_to if employee_data.reports_to else None

    if not line_manager:
        if employee_data.user_id and has_super_user_role(employee_data.user_id):
            line_manager = employee

    if not line_manager:
        if not skip_shift_supervisor and employee_data.shift_working:
            if employee_data.shift:
                line_manager = get_shift_supervisor(employee_data.shift, date)
                if line_manager:
                    return line_manager
            if not line_manager and employee_data.site:
                line_manager = frappe.db.get_value('Operations Site', employee_data.site, 'site_supervisor')
                if not line_manager:
                    project = frappe.db.get_value('Operations Site', employee_data.site, 'project')
                    if project:
                        line_manager = frappe.db.get_value('Project', project, 'project_manager')
        else:
            if employee_data.site:
                line_manager = frappe.db.get_value('Operations Site', employee_data.site, 'site_supervisor')

            if not line_manager and employee_data.shift:
                line_manager = get_shift_supervisor(employee_data.shift, date)

            if not line_manager:
                frappe.msgprint(
                    _("Please ensure that the Reports To or Operations Site Supervisor is set for {0}, Since the employee is not shift working".format(employee_data.employee_name)),
                    title= "Missing Data",
                    indicator="orange",
                    alert=True
                )

    return line_manager

@frappe.whitelist()
def has_super_user_role(user=None):
    '''
        A method to check the user is having super user role
        Default it will be the role 'Director'
        User having this role can be self approve configured documents like Shift Permission.
        The user having this role no need reports to, since it will be the same employee linked to the user.

        args:
            user: user ID, eg: employee123@one_fm.com

        return boolean(True if super user role exists in the given user's role list)
    '''
    if not user:
        user = frappe.session.user
    if user:
        # get the user roles
        user_roles = frappe.get_roles(user)
        # Check if the default super user role in the user role list
        if "Director" in user_roles:
            return True
        else:
            # Get configured super user in ONEFM General Setting
            super_user_role = frappe.db.get_single_value("ONEFM General Setting", "super_user_role")
            # Check if the super user role exists in the user role list
            if super_user_role and super_user_role in user_roles:
                return True
    return False


def get_approver_for_many_employees(supervisor=None):
    """
        Get document approver for employee by
        reports_to, shift_approver, site_approver
    """
    if not supervisor:
        supervisor = frappe.cache().get_value(frappe.session.user).employee
    roles = [i.role for i in frappe.db.sql("SELECT role FROM `tabONEFM Document Access Roles Detail`", as_dict=1)]
    has_roles = any([item in roles for item in frappe.get_roles(frappe.db.get_value('Employee', supervisor, 'user_id'))])
    if has_roles:
        return [i.name for i in frappe.db.get_list("Employee", ignore_permissions=True)]
    employees = [i.name for i in frappe.db.get_list('Employee', {'reports_to':supervisor}, "name", ignore_permissions=True)]
    operations_site = [i.name for i in frappe.db.get_list('Operations Site', {'site_supervisor':supervisor}, "name", ignore_permissions=True)]
    if operations_site:
        employees += [i.name for i in frappe.db.get_list('Employee', {'site':['IN', operations_site]}, "name", ignore_permissions=True) if not i.name in employees]
    operations_shift = [i.name for i in frappe.db.get_list('Operations Shift', {'supervisor':supervisor}, "name", ignore_permissions=True)]
    if operations_shift:
        employees += [i.name for i in frappe.db.get_list('Employee', {'shift':['IN', operations_shift]}, "name", ignore_permissions=True) if not i.name in employees]
    employees.append(supervisor)
    return employees


def get_other_managers(employee):
    """
        Return list of managers from shift,project and site for that employee
    """
    query = None
    emp_data = frappe.get_all("Employee",{'name':employee},['project','site','shift'])
    if emp_data:
        emp_data = emp_data[0]
        if emp_data.get('project'):
            if query:
                query +=f"""

                    UNION
                    SELECT project_manager as manager FROM `tabProject`
                    WHERE name = '{emp_data.get('project')}'

                    """
            else:
                query = f"""
                    SELECT project_manager  as manager  FROM `tabProject`
                    WHERE name = '{emp_data.get('project')}'  """
        if emp_data.get("site"):
            if query:
                query+=f"""

                    UNION

                    SELECT site_supervisor  as manager FROM `tabOperations Site`
                    WHERE name = '{emp_data.get('site')}' AND status = 'Active'

                    """
            else:
                query = f"""
                    SELECT site_supervisor as manager FROM `tabOperations Site`
                WHERE name = '{emp_data.get('site')}' AND status = 'Active'

                """
        if emp_data.get('shift'):
            if query:
                query+=f"""

                    UNION

                    SELECT supervisor as manager FROM `tabOperations Shift`
                WHERE name = '{emp_data.get('shift')}'  AND status = 'Active'

                    """
            else:
                query = f"""
                    SELECT supervisor  as manager FROM `tabOperations Shift`
                WHERE name = '{emp_data.get('shift')}' AND status = 'Active'

                """
        if not query:
            return []
        result_set = frappe.db.sql(query,as_dict=1)
        return [i.manager for  i in result_set] if result_set else []

    else:
        return []

def check_employee_permission_on_doc(doc):
    """
        Before loading document form, check if session user has access to view the doc data
        based on employee field.
    """
    try:
        if has_super_user_role(frappe.session.user):
            return
        approver_list = []
        if frappe.session.user not in ["Administrator", 'administrator']:
            session_employee = frappe.cache().get_value(frappe.session.user).employee

            roles = [i.role for i in frappe.db.sql("SELECT role FROM `tabONEFM Document Access Roles Detail` where parentfield = 'document_access_roles'", as_dict=1)]
            has_roles = any([item in roles for item in frappe.get_roles()])
            if not has_roles and (session_employee!=doc.employee):
                if (session_employee and doc.employee):
                    approver = get_approver(doc.employee)
                    if frappe.get_single("ONEFM General Setting").extend_user_permissions:
                        approver_list = get_other_managers(doc.employee)
                    approver_list.append(approver)

                    if session_employee not in approver_list:
                        if not doc.has_permission:
                            frappe.throw("You do not have permissions to access this document.")
    except Exception as e:
        pass


def post_login(self, session_end: str | None = None, audit_user: str | None = None):
    self.run_trigger("on_login")
    validate_ip_address(self.user)
    self.validate_hour()
    self.get_user_info()
    self.make_session(session_end=session_end, audit_user=audit_user)
    self.setup_boot_cache()
    self.set_user_info()

    # log administrator
    try:
        if frappe.session.user == 'Administrator':
            session = frappe.session.data
            environ = frappe._dict(frappe.local.request.environ)
            doc = frappe.get_doc(
                {
                'doctype':'Administrator Auto Log',
                'ip': session.session_ip,
                'login_time': session.last_updated,
                'session_expiry': session.session_expiry,
                'device': session.device,
                'session_country': json.dumps(session.session_country),
                'http_sec_ch_ua':environ.HTTP_SEC_CH_UA,
                'user_agent':environ.HTTP_USER_AGENT,
                'platform':environ.HTTP_SEC_CH_UA_PLATFORM,
                'ip_detail': json.dumps(requests.get(f'https://ipapi.co/{session.session_ip}/json/').json())
                }
            ).insert()
            frappe.db.commit()
        else:
            if not frappe.cache().get_value(frappe.session.user):
                try:
                    if not frappe.session.user:
                        frappe.cache().set_value(frappe.session.user, frappe._dict({}))
                    else:
                        employee = frappe.db.get_value('Employee', {'user_id':frappe.session.user }, 'name')
                        frappe.cache().set_value(frappe.session.user, frappe._dict({'employee':employee}))
                except:
                    frappe.cache().set_value(frappe.session.user, frappe._dict({}))
    except:
        pass



def validate_reports_to(self):
    if self.reports_to == self.name and self.designation != "General Manager":
        frappe.throw(frappe._("Employee cannot report to himself."))


def custom_validate_nestedset_loop(doctype, name, lft, rgt):
    if doctype == "Employee":
        return
    validate_loop(doctype, name, lft, rgt)

def is_assignment_exist_for_the_shift(shift_field, assignment_doctype, shift_name, date_field, assignment_after_date=None):
	'''
		Method to check assignment exists on or after a date for shift
		args:
			assignment_doctype is Employee Schedule/Shift Assignment
			shift_field is shift(Operations Shift)
			shift_name is self.name
			date_field is date/start_date
		return boolean
	'''
	if not assignment_after_date:
		assignment_after_date = today()
	assignments = frappe.db.exists(
		assignment_doctype,
		{
			shift_field: shift_name,
			date_field: ['>=', getdate(assignment_after_date)],
			'docstatus': 1
		}
	)

	return True if assignments else False

@frappe.whitelist()
def mark_suggestions_to_issue(suggestions):
	issue = frappe.new_doc('Issue')
	issue.subject = (suggestions[slice(78)]+"...") if len(suggestions) > 80 else suggestions
	issue.issue_type = get_issue_type("Feedback")
	issue.description = suggestions
	issue.save(ignore_permissions=True)

def get_issue_type(issue_type):
	exist_issue_type = frappe.db.exists('Issue Type', {'name': issue_type})
	if exist_issue_type:
		return issue_type
	else:
		new_issue_type = frappe.new_doc("Issue Type")
		new_issue_type.__newname = issue_type
		new_issue_type.save(ignore_permissions=True)
		return new_issue_type.name

def get_users_with_role_permitted_to_doctype(role, doctype=False):
	filtered_users = []
	users = get_users_with_role(role)
	for user in users:
		if has_permission(doctype=doctype, user=user):
			filtered_users.append(user)
	if filtered_users and len(filtered_users) > 0:
		return filtered_users
	return False

@frappe.whitelist()
def change_item_details(item, item_name=False, description=False):
    if not item_name and  not description:
        return
    item_obj = frappe.get_doc('Item', item)
    if item_name:
        item_obj.db_set("item_name", item_name)
    if description:
        item_obj.db_set("description", description)
    item_obj.db_set("change_request", True)


def translate_words(word: str, target_language_code: str="ar") -> str:
    if word:
        try:
            translated = GoogleTranslator(source='auto', target=target_language_code).translate(word)
            return translated
        except:
            frappe.log_error(message=frappe.get_traceback(), title="Error while translating word")
            return word
    return word


def custom_validate_interviewer(self):
    if frappe.session.user != "Guest":
        applicable_interviewers = get_applicable_interviewers(self.interview)
        if self.interviewer not in applicable_interviewers:
            frappe.throw(
                _("{0} is not allowed to submit Interview Feedback for the Interview: {1}").format(
                    frappe.bold(self.interviewer), frappe.bold(self.interview)
                )
            )



@frappe.whitelist()
def get_current_shift(employee, attach_upcoming_shifts=False):
    try:
        nowtime = now_datetime()
        sql = f"""
            SELECT sa.*,
                DATE_SUB(sa.start_datetime, INTERVAL st.begin_check_in_before_shift_start_time MINUTE) as checkin_time,
                DATE_ADD(sa.end_datetime, INTERVAL st.allow_check_out_after_shift_end_time MINUTE) as checkout_time,
                sa.end_datetime as actual_end_time
            FROM `tabShift Assignment` sa
            JOIN `tabShift Type` st ON sa.shift_type = st.name
            WHERE sa.employee="{employee}"
            AND sa.status="Active"
            AND sa.docstatus=1
            AND '{nowtime}' >= DATE_SUB(sa.start_datetime, INTERVAL st.begin_check_in_before_shift_start_time MINUTE)
            AND '{nowtime}' <= DATE_ADD(sa.end_datetime, INTERVAL st.allow_check_out_after_shift_end_time MINUTE)
            ORDER BY sa.start_datetime ASC
            """

        shifts = frappe.db.sql(sql, as_dict=1)
        if not shifts:
            return False

        # Find the current shift
        current_shift = None
        is_current_shift_completed = False # Flag to check if employee has checked in and out for the current shift

        for shift in shifts:
            # Check if the shift is currently active
            checkins = frappe.db.get_all(
                "Employee Checkin",
                filters={"employee": employee, "shift_assignment": shift.name},
                fields=["log_type", "time", "shift_assignment"],
                order_by="time desc",
                limit_page_length=0,
            )

            if checkins:
                # Temporary flag so callers can know completion state without DB write
                has_in = any(log.log_type == "IN" for log in checkins)
                has_out = any(log.log_type == "OUT" for log in checkins)
                is_current_shift_completed = bool(has_in and has_out)

                last_log = checkins[0]
                # CASE 1: Last log is IN → Shift is active
                if last_log.log_type == "IN":
                    if shift.checkin_time <= nowtime <= shift.checkout_time:
                        current_shift = shift
                        break
                # CASE 2: Last log is OUT → Only skip if within grace period
                elif last_log.log_type == "OUT":
                    # Check if OUT happened during grace period
                    if shift.actual_end_time <= last_log.time <= shift.checkout_time:
                        continue  # Skip this shift, check next one
                    else:
                        current_shift = shift
                        break                
            else:
                # Allow checkin if within window
                if shift.checkin_time <= nowtime <= shift.checkout_time:
                    current_shift = shift
                    break

        # Prepare response
        response = {}
        
        if current_shift:
            # Current shift found
            data = frappe.get_doc("Shift Assignment", current_shift.name)

            data.is_completed = is_current_shift_completed # Carry over temporary completion flag (non-persistent)

            if current_shift.checkin_time > nowtime:
                minutes = int((current_shift.checkin_time - nowtime).total_seconds() / 60)
                response = {"type": "Early", "data": data, "time": minutes}
            elif current_shift.checkout_time < nowtime:
                minutes = int((nowtime - current_shift.checkout_time).total_seconds() / 60)
                response = {"type": "Late", "data": data, "time": minutes}
            else:
                response = {"type": "On Time", "data": data, "time": 0}
            
            # Attach upcoming shifts if requested
            if attach_upcoming_shifts:
                upcoming_shifts = [
                    frappe.get_doc("Shift Assignment", shift.name)
                    for shift in shifts
                    if shift.name != current_shift.name
                ]
                response["upcoming_shifts"] = upcoming_shifts
            
            return response
        
        # No active shift found - find next upcoming shift
        target_shift = None
        for shift in shifts:
            if shift.checkin_time > nowtime:  # Next shift starting in the future
                target_shift = shift
                break
        
        if not target_shift:
            # If no upcoming shift found, use first shift as target
            target_shift = shifts[0] if shifts else None
        
        if target_shift:
            data = frappe.get_doc("Shift Assignment", target_shift.name)
            minutes = int((target_shift.checkin_time - nowtime).total_seconds() / 60)
            response = {"type": "Upcoming", "data": data, "time": minutes}
            
            # Attach upcoming shifts if requested
            if attach_upcoming_shifts:
                upcoming_shifts = [
                    frappe.get_doc("Shift Assignment", shift.name)
                    for shift in shifts
                    if shift.name != target_shift.name
                ]
                response["upcoming_shifts"] = upcoming_shifts
            
            return response
        
        return False
    except Exception as e:
        frappe.log_error(message=frappe.get_traceback(), title="Error while getting current shift")
        return False



@frappe.whitelist()
def check_existing():
    """API to determine the applicable Log type.
    The api checks employee's last lcheckin log type. and determine what next log type needs to be
    Returns:
        True: The log in was "IN", so his next Log Type should be "OUT".
        False: either no log type or last log type is "OUT", so his next Ltg Type should be "IN".
    """
    employee = frappe.get_value("Employee", {"user_id": frappe.session.user})
    if not employee:
        return response("Employee not found", 404, None, "Employee not found")
    shift_exists = get_current_shift(employee)
    if not shift_exists:
        return response("Resource Not Found", 404, None, "No Active Shift Found")

    if shift_exists['type'] == "On Time":
        curr_shift = shift_exists['data']
    if not curr_shift:
        return response("Employee not found", 404, None, "Employee not found")
    log_type = curr_shift.get_next_checkin_log_type()
    if log_type=='IN':
        return response("success", 200, True, "")
    return response("success", 200, False, "")

def fetch_attendance_manager_user() -> str:
    attendance_manager = frappe.db.get_single_value("ONEFM General Setting", "attendance_manager")
    if attendance_manager:
        attendance_manager_user = frappe.db.get_value("Employee", {"name": attendance_manager}, "user_id")
        if attendance_manager_user:
            return attendance_manager_user
    return ""

def get_standard_notification_template(description, doc_link):
    message_html = '<p>{{message_heading}}'
    msg_details = [
        {'label':'Document Type', 'value': '{{doctype}}'},
        {'label':'Document Name', 'value': '{{name}}'},
        {'label':'Description', 'value': description},
        {'label':'Content', 'value': '{{name}} Employee ID has changed to {{employee_id}}'},
        {'label':'Document Link', 'value': doc_link},
    ]
    if msg_details:
        message_html += '''
        <br/>
        The details are as follows:
        <br/>
        <table cellpadding="0" cellspacing="0" border="1" style="border-collapse: collapse;">
            <thead>
                <tr>
                    <th style="padding: 10px; text-align: left; background-color: #f2f2f2;">Label</th>
                    <th style="padding: 10px; text-align: left; background-color: #f2f2f2;">Value</th>
                </tr>
            </thead>
        <tbody>
        '''
        for msg_detail in msg_details:
            message_html += '''
            <tr>
                <td style="padding: 10px;">'''+msg_detail['label']+'''</td>
                <td style="padding: 10px;">'''+msg_detail['value']+'''</td>
            </tr>
            '''
        message_html += '</tbody></table>'
    message_html += '</p>'

    return message_html

def get_sender_email() -> str | None:
    return frappe.db.get_single_value("HR Settings", "sender_email")

@frappe.whitelist()
def send_birthday_reminders():
    """Send employee birthday reminders when birthday reminders are enabled."""
    from hrms.controllers.employee_reminders import send_birthday_reminder, get_employees_who_are_born_today, get_birthday_reminder_text_and_message

    to_send = cint(frappe.db.get_single_value("HR Settings", "send_birthday_reminders")) or is_scheduler_emails_enabled()
    if not to_send:
        return

    sender = get_sender_email()
    if not sender:
        return

    employees_born_today = get_employees_who_are_born_today()

    for company, birthday_persons in employees_born_today.items():
        employee_emails = get_users_for_reminders(birthday=True)

        birthday_person_emails = [birthday_person.get("user_id") for birthday_person in birthday_persons]
        recipients = list(set(employee_emails) - set(birthday_person_emails))

        reminder_text, message = get_birthday_reminder_text_and_message(birthday_persons)
        if recipients and len(recipients) > 0:
            send_birthday_reminder(recipients, reminder_text, birthday_persons, message, sender)

        if birthday_persons and len(birthday_persons) > 1:
            # special email for people sharing birthdays
            for person in birthday_persons:
                if not person.get('user_id'):
                    continue
                allowed_to_remind = get_users_for_reminders(birthday=True, user_id=person.get('user_id'))
                if allowed_to_remind:
                    others = [d for d in birthday_persons if d != person]
                    reminder_text, message = get_birthday_reminder_text_and_message(others)
                    send_birthday_reminder(person.get('user_id'), reminder_text, others, message, sender)

def get_users_for_reminders(birthday=False, anniversary=False, user_id=False):
    """Returns a list of user IDs for employees who have opted in for birthday or anniversary reminders."""
    allowed_users = []
    if not birthday and not anniversary:
        return allowed_users

    filters = {}
    if birthday:
        filters["custom_enable_employee_birthday_notification"] = 1
    if anniversary:
        filters["custom_enable_work_anniversary_notification"] = 1
    if user_id:
        filters["name"] = user_id

    users = frappe.get_all(
        "Notification Settings",
        filters=filters,
        fields=['name']
    )
    if users:
        for user in users:
            if is_user_id_company_prefred_email_in_employee(user.name):
                allowed_users.append(user.name)
    return allowed_users

@frappe.whitelist()
def send_work_anniversary_reminders():
    """Send Employee Work Anniversary Reminders if 'Send Work Anniversary Reminders' is checked"""
    from hrms.controllers.employee_reminders import send_work_anniversary_reminder, get_employees_having_an_event_today,get_work_anniversary_reminder_text
    to_send = cint(frappe.db.get_single_value("HR Settings", "send_work_anniversary_reminders")) or is_scheduler_emails_enabled()
    if not to_send:
        return

    sender = get_sender_email()
    employees_joined_today = get_employees_having_an_event_today("work_anniversary")

    message = _("A friendly reminder of an important date for our team.")
    message += "<br>"
    message += _("Everyone, let’s congratulate them on their work anniversary!")

    for company, anniversary_persons in employees_joined_today.items():
        employee_emails = get_users_for_reminders(anniversary=True)

        anniversary_person_emails = [get_employee_email(doc) for doc in anniversary_persons]
        recipients = list(set(employee_emails) - set(anniversary_person_emails))

        reminder_text = get_work_anniversary_reminder_text(anniversary_persons)
        send_work_anniversary_reminder(recipients, reminder_text, anniversary_persons, message, sender)

        if len(anniversary_persons) > 1:
            # email for people sharing work anniversaries
            for person in anniversary_persons:
                person_email = person["user_id"] or person["personal_email"] or person["company_email"]
                if frappe.get_value("Notification Settings",person['user_id'],'custom_enable_work_anniversary_notification'):
                    others = [d for d in anniversary_persons if d != person]
                    reminder_text = get_work_anniversary_reminder_text(others)
                    send_work_anniversary_reminder(person_email, reminder_text, others, message, sender)



def return_bpmn_tasks_from_reliever(employee: str) -> None:
    """Hand back the Processa tasks a reliever is holding for this employee.

    Called wherever an employee stops being on leave. Without it a task that was
    redirected to a reliever stays with them for good, because the redirect only
    ever happens when the task first becomes active.
    """
    user = frappe.db.get_value("Employee", employee, "user_id")
    if not user:
        return
    try:
        from processa.processa_engine.assignment import (
            restore_tasks_on_return,
        )

        restore_tasks_on_return(user)
    except Exception:
        frappe.log_error(
            title=f"Returning Processa tasks from reliever failed for {employee}",
            message=frappe.get_traceback(),
        )


@frappe.whitelist()
def set_employee_status():
    from one_fm.one_fm.doctype.reliever_assignment.reliever_assignment import assign_responsibilities ,reassign_responsibilities
    # Get today's date
    
    current_date = getdate(today())
    
    # Fetch all relevant leave applications
    all_leaves = frappe.get_all('Leave Application',
        filters={
            'status': 'Approved',
            'from_date': ['<=', current_date],
            'to_date': ['>=', add_days(current_date, -1)],
            "leave_type": ["IN", fetch_leave_types_update_employee_status()],
            "docstatus":1
        },
        fields=['employee', 'employee.status', 'from_date', 'to_date', 'custom_reliever_', 'name']
    )
    leaves_starting_today = frappe.get_all('Leave Application',
        filters={
            'status': 'Approved',
            'from_date': current_date,
            
            "docstatus":1
        },
        fields=['employee', 'leave_type', 'employee.status', 'from_date', 'to_date', 'custom_reliever_', 'name']
    )
    leaves_ending_yesterday = frappe.get_all('Leave Application',
        filters={
            'status': 'Approved',
            'to_date': add_days(current_date, -1),
            
            "docstatus":1
        },
        fields=['employee', 'employee.status', 'from_date', 'to_date', 'custom_reliever_', 'name']
    )
    all_leaves_ = frappe.get_all('Leave Application',
        filters={
            'status': 'Approved',
            "leave_type": ["IN", fetch_leave_types_update_employee_status()],
            "docstatus":1
        },
        fields=['employee', 'employee.status', 'from_date', 'to_date', 'custom_reliever_', 'name']
    )
   
    if not all_leaves:
        frappe.log_error(title=_("No employees found with approved leave applications for today or earlier."))
        return

    # Split into leaves_ending and leaves_starting
    leaves_ending = [leave for leave in all_leaves if current_date == add_days(getdate(leave['to_date']), 1) and leave['status'] == "Vacation"]
    leaves_starting = [leave for leave in all_leaves if current_date == getdate(leave['from_date'])]
    
    employees_set_to_vacation = 0
    employees_set_to_active = 0
    try:
        # Process leaves_ending first so employees with concurrent leaves are set to 'Active' before setting Back to 'Vacation'
        for leave in leaves_ending:
            employee = leave['employee']
            status = leave['status']
            from_date = leave['from_date']
            leave_application = leave['name']
            to_date = leave['to_date']
            reliever = leave.get('custom_reliever_', None)
            frappe.db.set_value('Employee', employee, 'status', 'Active')
            return_bpmn_tasks_from_reliever(employee)
            if reliever and frappe.db.exists("Reliever Assignment", {"leave_application": leave_application}):
                # frappe.enqueue(reassign_responsibilities, leave_application=leave_application)
                reassign_responsibilities(leave_application=leave_application)
                employees_set_to_active += 1
        frappe.db.commit() 
        # Process leaves_starting
        for leave in leaves_starting:
            employee = leave['employee']
            from_date = leave['from_date']
            leave_application = leave['name']
            to_date = leave['to_date']
            reliever = leave.get('custom_reliever_', None)
            frappe.db.set_value('Employee', employee, 'status', 'Vacation')
            if reliever:
                
                # frappe.enqueue(assign_responsibilities, leave_application=leave_application)
                assign_responsibilities(leave_application=leave_application)
                employees_set_to_vacation += 1
            frappe.db.sql(
                '''
                DELETE FROM `tabEmployee Schedule` WHERE
                employee = %s AND
                date BETWEEN %s AND %s;
                ''', (employee, from_date, to_date)
            )
            

        frappe.db.commit()
        frappe.log(_("Employee statuses updated: {0} set to 'Vacation', {1} set to 'Active'.")
                .format(employees_set_to_vacation, employees_set_to_active))
    except:
        frappe.log_error(message=frappe.get_traceback(), title="Error occurred while trying to reassign duties")


def send_pending_alm_checkout_notifications():
    """
    Daily scheduler job: checks for submitted ALM (OUT) records flagged with
    custom_notify_on_leave_start=1 whose linked Leave Application has now started
    (from_date <= today). Sends the checkout notification email and clears the flag.
    """
    from one_fm.accommodation.doctype.accommodation_leave_movement.accommodation_leave_movement import (
        send_alm_checkout_notification,
    )

    pending_alms = frappe.get_all(
        "Accommodation Leave Movement",
        filters={
            "type": "OUT",
            "docstatus": 1,
            "custom_notify_on_leave_start": 1,
        },
        fields=["name", "leave_application"],
    )

    for alm in pending_alms:
        if not alm.leave_application:
            # No leave application linked — clear the flag and skip
            frappe.db.set_value(
                "Accommodation Leave Movement", alm.name,
                "custom_notify_on_leave_start", 0
            )
            continue

        leave_from_date = frappe.db.get_value(
            "Leave Application", alm.leave_application, "from_date"
        )

        if leave_from_date and getdate(leave_from_date) <= getdate(today()):
            send_alm_checkout_notification(alm.name)
            frappe.db.set_value(
                "Accommodation Leave Movement", alm.name,
                "custom_notify_on_leave_start", 0
            )

    frappe.db.commit()


def send_pending_alm_checkin_notifications():
    """
    Daily scheduler job: checks for submitted ALM (IN) records flagged with
    custom_notify_on_leave_end=1 whose linked Leave Application's resumption_date
    has been reached (resumption_date <= today). Sends the check-in notification
    email and clears the flag.
    """
    from one_fm.accommodation.doctype.accommodation_leave_movement.accommodation_leave_movement import (
        send_alm_checkin_notification,
    )

    pending_alms = frappe.get_all(
        "Accommodation Leave Movement",
        filters={
            "type": "IN",
            "docstatus": 1,
            "custom_notify_on_leave_end": 1,
        },
        fields=["name", "checkin_reference"],
    )

    for alm in pending_alms:
        if not alm.checkin_reference:
            # No check-out reference linked — clear the flag and skip
            frappe.db.set_value(
                "Accommodation Leave Movement", alm.name,
                "custom_notify_on_leave_end", 0
            )
            continue

        leave_application = frappe.db.get_value(
            "Accommodation Leave Movement", alm.checkin_reference, "leave_application"
        )

        if not leave_application:
            frappe.db.set_value(
                "Accommodation Leave Movement", alm.name,
                "custom_notify_on_leave_end", 0
            )
            continue

        resumption_date = frappe.db.get_value(
            "Leave Application", leave_application, "resumption_date"
        )

        if resumption_date and getdate(resumption_date) <= getdate(today()):
            send_alm_checkin_notification(alm.name)
            frappe.db.set_value(
                "Accommodation Leave Movement", alm.name,
                "custom_notify_on_leave_end", 0
            )

    frappe.db.commit()




def is_holiday(employee, date=None, raise_exception=True,include_weekly_off = False):
    try:
        date = today() if not date else date
        holiday_list = get_holiday_list_for_employee(employee.name, raise_exception)
        if not holiday_list:
            return ((False,"",None) if include_weekly_off else (False, ""))
        holidays = frappe.db.get_value("Holiday", {"parent": holiday_list, "holiday_date": date}, ["weekly_off"], as_dict=1)
        if holidays:
            message = f"Dear {employee.employee_name}, Today is your day off.  Happy Recharging!." if holidays.weekly_off else "Today is your holiday, have fun"
            return ((True, message,holidays.weekly_off) if include_weekly_off else (True, message))
        return ((False,"",None) if include_weekly_off else (False, ""))
    except Exception as e:
        frappe.log_error(message = frappe.get_traceback(), title = "Error while validating Holiday")
        return ((False,"",None) if include_weekly_off else (False, ""))


def get_service(employee_email, api, version, scopes):
    """Google client acting as ``employee_email`` (domain-wide delegation).

    The key comes from ONEFM General Setting > Google > Service Account JSON,
    falling back to private/files/gcp.json for sites still carrying the file —
    see one_fm.one_fm.google_credentials, which logs when the file is used.

    Returning None on a configuration problem is kept deliberately: every caller
    here is a notification side-effect (out-of-office, task sync), and failing
    an employee's leave submission because Google is misconfigured would be
    worse than not setting their auto-reply. The reason is logged.
    """
    from one_fm.one_fm.google_credentials import GoogleCredentialError, get_service as _google_service

    try:
        return _google_service(api, version, scopes, subject=employee_email)
    except GoogleCredentialError as e:
        frappe.log_error(title="Google service account not configured", message=str(e))
        return
    except Exception:
        frappe.log_error(
            title="Error building Google service", message=frappe.get_traceback()
        )
        return


def set_out_of_office(employee_email, start_date, end_date, custom_reliever_name, custom_reliever, employee_name):
    try:
        service = get_service(employee_email, 'gmail', 'v1', ['https://www.googleapis.com/auth/gmail.settings.basic'])

        start_date_rfc3339 = start_date.strftime('%Y-%m-%dT%H:%M:%S') + 'Z'
        end_date_rfc3339 = end_date.strftime('%Y-%m-%dT%H:%M:%S') + 'Z'

        vacation_settings = {
            "enableAutoReply": True,
            "responseSubject": f"{employee_name} is Currently On Leave",
            "responseBodyPlainText": f"Thank you for reaching out. I am currently on vacation and will be unavailable from {start_date} to {end_date}. For urgent matters, please contact {custom_reliever_name} at {custom_reliever}. If still unresolved, I will respond to your message upon my return.",
            "restrictToContacts": False,
            "restrictToDomain": False,
            "startTime": int(datetime.strptime(start_date_rfc3339, '%Y-%m-%dT%H:%M:%SZ').timestamp() * 1000),
            "endTime": int(datetime.strptime(end_date_rfc3339, '%Y-%m-%dT%H:%M:%SZ').timestamp() * 1000)
        }

        service.users().settings().updateVacation(userId='me', body=vacation_settings).execute()
        frappe.msgprint(f"Out-of-office set for {employee_email} from {start_date} to {end_date}.")
    except Exception as e:
        frappe.log_error(title="Failed to set out-of-office - {0} - {1}".format(employee_email, start_date), message=str(e))


def disable_out_of_office(employee_email):
    try:
        service = get_service(employee_email, 'gmail', 'v1', ['https://www.googleapis.com/auth/gmail.settings.basic'])

        vacation_settings = {
            "enableAutoReply": False
        }

        service.users().settings().updateVacation(userId='me', body=vacation_settings).execute()
        frappe.msgprint(f"Out-of-office disabled for {employee_email}.")
    except Exception as e:
        frappe.log_error(title="Failed to disable out-of-office", message=str(e))

@frappe.whitelist()
def queue_set_out_of_office_for_leaves():
    frappe.enqueue(set_out_of_office_for_leaves, queue='long', timeout=800)


def set_out_of_office_for_leaves():
    today = datetime.now().date()

    # Query Leave records
    leaves = frappe.get_all('Leave Application', filters={
        'from_date': ['<=', today],
        'to_date': ['>=', today],
        'status': ['=', 'Approved'],
        'leave_type': ['IN', fetch_leave_types_update_employee_status()]
    }, fields=['employee.user_id', 'from_date', 'to_date', 'custom_reliever_', 'employee.employee_name', 'name'])

    for leave in leaves:
        employee_email = leave['user_id']
        from_date = leave['from_date']
        to_date = leave['to_date']
        employee_name = leave['employee_name']
        reliever_id = leave['custom_reliever_']
        leave_application_name = leave['name']

        custom_reliever_name = ''
        custom_reliever = ''
        if reliever_id:
            reliever = frappe.get_doc('Employee', reliever_id)
            custom_reliever_name = reliever.employee_name
            custom_reliever = reliever.user_id

        if employee_email:

            set_out_of_office(employee_email, from_date, to_date, custom_reliever_name, custom_reliever, employee_name)
            add_calendar_event(employee_email, from_date, to_date, employee_name, leave_application_name)



def update_assurance_level_task():
    today = datetime.now().date()
    condition_1 = frappe.get_all(
        'Employee',
        filters=[
            ['status', '=', 'Active'],
            ['one_fm_civil_id', 'not in', ['', 'NONE']],
            ['custom_civil_id_assurance_level', '!=', 'High'],
            ['civil_id_expiry_date', 'is', 'set'],
            ['civil_id_expiry_date', '!=', '']
        ],
        fields=['employee', 'one_fm_civil_id', 'custom_civil_id_assurance_level', 'civil_id_expiry_date']
    )
    condition_2 = frappe.get_all(
        'Employee',
        filters=[
            ['status', '=', 'Active'],
            ['one_fm_civil_id', 'not in', ['', 'NONE']],
            ['custom_civil_id_assurance_level', '=', 'High'],
            ['civil_id_expiry_date', '<=', today]
        ],
        fields=['employee', 'one_fm_civil_id', 'custom_civil_id_assurance_level', 'civil_id_expiry_date']
    )
    employees = condition_1 + condition_2

    for employee in employees:
        expiry_date = employee.get("civil_id_expiry_date")
        if isinstance(expiry_date, date):
            employee["civil_id_expiry_date"] = expiry_date.isoformat()
    
    verification_level = call_to_get_assurance_level(employees)

    if not isinstance(verification_level, list):
        frappe.log_error(
            message=f"API call failed or returned invalid response: {verification_level}",
            title="Update Assurance Level Task - API Error"
        )
        return False
    
    verification_dict = {ver['employee']: ver['customCivilIdAssuranceLevel'] for ver in verification_level}
    for employee in employees:
        verification_level_value = verification_dict.get(employee['employee'])
        if verification_level_value:
            frappe.db.set_value('Employee', employee['employee'], 'custom_civil_id_assurance_level', verification_level_value)
    
    return True

def call_to_get_assurance_level(employees):
    response = None
    try:
        api_key = frappe.conf.bulbul_api_wrapper_key
        api_wrapper_base_url = frappe.db.get_single_value("Bumblebee Settings", "end_user_api_base_url")
        if isinstance(employees, str):
            url = f"{api_wrapper_base_url}/api/DigitalSigning/CheckMobileIdentity/{employees}"
            headers = {'accept': 'text/plain','ApiKey': f'{api_key}'}
            response = requests.get(url, headers=headers, timeout=30)
            if response.status_code == 200:
                data = response.json()
                return data.get("data", None)
            else:
                frappe.log_error(
                    title="ERROR CALLING ASSURANCE API",
                    message=f"Status: {response.status_code}\nBody: {response.text}"
                )
                return {"error": response.status_code, "title": response.text}
        else:
            url = f"{api_wrapper_base_url}/api/DigitalSigning/BulkCheckMobileIdentity"
            headers = {'Content-Type': 'application/json','ApiKey': f'{api_key}'}
            batch_size=100
            all_results = []
            for i in range(0, len(employees), batch_size):
                batch = employees[i:i + batch_size]
                try:
                    response = requests.post(url, headers=headers, json=batch, timeout=180)
                    if response.status_code == 200:
                        data = response.json()
                        batch_result = data.get("data", [])
                        all_results.extend(batch_result)
                        frappe.msgprint(f"Batch {i} sent successfully.")
                    else:
                        frappe.log_error(
                            message=f"Status: {response.status_code}\nBody: {response.text}",
                            title="Error calling assurance API"
                        )
                        return {"error": response.status_code, "title": response.text}
                except Exception as e:
                        frappe.log_error(message=frappe.get_traceback(), title="Error calling assurance API")
                        return {"error": str(e), "title": "API call failed"}
            return all_results
    except Exception as e:
        frappe.log_error(message=frappe.get_traceback(), title=f"An error occurred while making the API call: {str(e)}")
        return {"error": str(e), "title": "API Call Failed"}


@frappe.whitelist()
def update_active_employees_assurance_level():
    frappe.enqueue(update_assurance_level_task,
        queue='long',
        timeout=1800
    )
    frappe.msgprint("The bulk updating of assurance level  process has been initiated and is running in the background.")
    return True

def background_enqueue_run(report_name, filters=None, user=None):
	"""run reports in background"""
	if not user:
		user = frappe.session.user
	report = get_report_doc(report_name)
	track_instance = \
		frappe.get_doc({
			"doctype": "Prepared Report",
			"report_name": report_name,
			"filters": json.dumps(json.loads(filters)),
			"ref_report_doctype": report_name,
			"report_type": report.report_type,
			"query": report.query,
			"module": report.module,
		})
	track_instance.insert(ignore_permissions=True)
	frappe.db.commit()
	return {
		"name": track_instance.name,
		"redirect_url": get_url_to_form("Prepared Report", track_instance.name)
	}

@frappe.whitelist()
def get_current_year_and_week():
    dt = now_datetime()
    iso_year, week_number, _ = dt.isocalendar()
    return {
        "year": iso_year,
        "week": week_number
    }

def update_fields_in_doctypes(data):
	"""
	Update multiple Doctypes with different filters and fields.

	:param data: List of dicts, each with keys:
		- doctype: str
		- filters: dict
		- field_value_map: dict

	Example:
	[
		{
			"doctype": "Operations Post",
			"filters": {"site": self.name, "project": doc_before_save.project},
			"field_value_map": {"project": self.project, "site": self.name}
		}
	]
	"""
	for entry in data:
		doctype = entry.get("doctype")
		filters = entry.get("filters")
		field_value_map = entry.get("field_value_map")

		if doctype and filters and field_value_map:
			if frappe.db.exists(doctype, filters):
				docs = frappe.get_all(doctype, filters=filters, pluck="name")
				for docname in docs:
					doc = frappe.get_doc(doctype, docname)
					for field, value in field_value_map.items():
						doc.set(field, None)   # Clear the field to reset fetched values
						doc.set(field, value)  # Re-set the actual value
					doc.save()

def get_json_file(file_name, folder):
    """
    Load and return JSON data from a file in the specified folder.

    Args:
        file_name (str): The name of the JSON file (must end with `.json`).
        folder (str): The absolute path to the folder containing the JSON file.

    Returns:
        dict: Parsed JSON data from the file.
    """
    data = {}
    if not file_name.endswith(".json"):
        frappe.log_error(
            title="Only JSON files are allowed",
            message=f"Please ensure the file ends with '.json': {file_name}",
        )
        return data

    file_path = os.path.join(folder, file_name)

    if not os.path.isfile(file_path):
        frappe.log_error(title="JSON file not found", message=file_path)
        return data

    try:
        with open(file_path, "r") as f:
            data = json.load(f)

    except json.JSONDecodeError as e:
        frappe.log_error(title="Invalid JSON format in file", message=f"{file_path}\n\n{e}")

    except Exception as e:
        frappe.log_error(title="Error while reading JSON file", message=f"{file_path}\n\n{e}")

    return data

def get_workflow_action_buttons_html(doc, user):
    from one_fm.overrides.workflow import get_next_possible_transitions
    doctype = doc.get('doctype')
    workflow = get_workflow_name(doctype)
    message_html = ""
    if workflow:
        transitions = get_next_possible_transitions(
            workflow, get_doc_workflow_state(doc), doc
        )

        action_details = []

        for transition in transitions:
            if transition.get("custom_requires_frontend_input") or transition.get("require_digital_signature"):
                action_name = f"{transition.action} (open in ERP)"
                action_link = f"{frappe.utils.get_url()}/app/{doctype.lower().replace(' ', '-')}/{doc.name}"
            else:
                action_name = transition.action
                action_link = get_confirm_workflow_action_url(doc, transition.action, user)

            action_details.append(
                frappe._dict(
                    {
                        "action_name": action_name,
                        "action_link": action_link,
                    }
                )
            )

        if action_details and len(action_details) > 0:
            message_html += "<div>"
            for action in action_details:
                message_html += '<a href="{0}" class="btn btn-primary btn-action" style="margin-right: 10px; margin-bottom: 10px">{1}</a>'.format(
                    action.action_link, action.action_name
                )
            message_html += "</div>"

    return message_html


def fetch_leave_types_update_employee_status():
    return set(frappe.db.get_list("Leave Type", {"custom_update_employee_status_to_vacation": True}, pluck="name"))


# --- Calendar: Block leave period ---
def add_calendar_event(employee_email, start_date, end_date, employee_name, leave_application_name):
    """
    Create a Google Calendar event for an employee's leave period.

    This function adds an "Out of Office" event to the employee's Google Calendar
    for the specified leave period, saves the event ID in the Leave Application document,
    and commits the changes to the database.

    Args:
        employee_email (str): The email address of the employee.
        start_date (datetime.date): The start date of the leave.
        end_date (datetime.date): The end date of the leave.
        employee_name (str): The name of the employee.
        leave_application_name (str): The name of the Leave Application document.

    Side Effects:
        - Creates a calendar event in Google Calendar.
        - Stores the event ID in the Leave Application record.
        - Commits changes to the database.
        - Displays a message to the user.
        - Logs errors if any occur.
    """
    try:
        service = get_service(
            employee_email,
            "calendar",
            "v3",
            ["https://www.googleapis.com/auth/calendar"]
        )

        event = {
            "summary": f"Out of Office - {employee_name}",
            "start": {
                "dateTime": start_date.strftime('%Y-%m-%dT00:00:00'),
                "timeZone": "Asia/Kuwait"
            },
            "end": {
                "dateTime": (end_date + timedelta(days=1)).strftime('%Y-%m-%dT00:00:00'),
                "timeZone": "Asia/Kuwait"
            },
            "transparency": "opaque",
            "eventType": "outOfOffice",
            "visibility": "default"
        }
        
        created_event = service.events().insert(calendarId='primary', body=event).execute()
        event_id = created_event.get("id")

        frappe.db.set_value("Leave Application", leave_application_name, "custom_google_event_id", event_id)
        frappe.db.commit()


        frappe.msgprint(f"Calendar event created for {employee_email} leave.")
    except Exception as e:
        frappe.log_error(title="Failed to create calendar event - {0} - {1}".format(employee_email, leave_application_name), message=str(e))


def cancel_calendar_event(employee_email, leave_application_name):
    """
    Cancel the Google Calendar event associated with a leave application.

    This function fetches the event ID stored in the Leave Application document,
    deletes the corresponding event from the employee's Google Calendar, and
    clears the event ID from the Leave Application record.

    Args:
        employee_email (str): The email address of the employee whose calendar event should be cancelled.
        leave_application_name (str): The name of the Leave Application document.

    Side Effects:
        - Deletes the calendar event from Google Calendar.
        - Updates the Leave Application record to remove the event ID.
        - Commits changes to the database.
        - Displays a message to the user.
        - Logs errors if any occur.
    """
    try:
        # fetch saved event id
        event_id = frappe.db.get_value("Leave Application", leave_application_name, "custom_google_event_id")
        if not event_id:
            frappe.msgprint(f"No event ID found for Leave Application {leave_application_name}")
            return

        service = get_service(
            employee_email,
            "calendar",
            "v3",
            ["https://www.googleapis.com/auth/calendar"]
        )

        service.events().delete(calendarId='primary', eventId=event_id).execute()

        frappe.db.set_value("Leave Application", leave_application_name, "custom_google_event_id", None)
        frappe.db.commit()

        frappe.msgprint(f"Out-of-office event {event_id} deleted for {employee_email}")
    except Exception as e:
        frappe.log_error(title="Failed to cancel calendar event", message=str(e))

        
def check_consecutive_absences_task():
    """
    Scheduled job that checks for employees absent for 7 consecutive days.
    If found, it triggers the report and notification.
    """

    # Get the data for the report
    absent_employees = get_consecutive_absences_data()

    if absent_employees:
        send_absences_notification(absent_employees)

def get_consecutive_absences_data(filters=None):
    """
    Finds and returns a list of employees with 7 or more consecutive absences,
    including the start and end dates of the absence period, and department.
    """
    CONSECUTIVE_ABSENCE_THRESHOLD = 7
    if filters and filters.get("start_date") and filters.get("end_date"):
        start_date = frappe.utils.getdate(filters.get("start_date"))
        end_date = frappe.utils.getdate(filters.get("end_date"))
        days_diff = (end_date - start_date).days + 1
        if days_diff < CONSECUTIVE_ABSENCE_THRESHOLD:
            return []
    else:
        end_date = datetime.now().date()
        start_date = end_date - timedelta(days=9)

    conditions = ""
    query_filters = {'start_date': start_date, 'end_date': end_date}

    if filters and filters.get("employee"):
        conditions += " AND t1.employee = %(employee)s"
        query_filters['employee'] = filters.get('employee')

    if filters and filters.get("department"):
        conditions += " AND t2.department = %(department)s"
        query_filters['department'] = filters.get('department')

    absent_periods = frappe.db.sql(f"""
        SELECT
            t1.employee,
            t1.employee_name,
            t2.department,
            MIN(t1.attendance_date) as start_date,
            MAX(t1.attendance_date) as end_date,
            COUNT(t1.name) as no_of_days
        FROM
            `tabAttendance` t1
        JOIN
            `tabEmployee` t2 ON t1.employee = t2.name
        WHERE
            t1.status = 'Absent'
            AND t1.attendance_date BETWEEN %(start_date)s AND %(end_date)s
            AND t2.status = 'Active'
            {conditions}
        GROUP BY
            t1.employee, t2.department
        HAVING
            COUNT(t1.name) >= {CONSECUTIVE_ABSENCE_THRESHOLD}
    """, query_filters, as_dict=True)

    return absent_periods


def send_absences_notification(absent_employees):
    """
    Sends an ERPNext notification to a specified recipient.
    """
    report_link_url = "/app/query-report/7-Day Consecutive Absences"
    clickable_link = f'<a href="{report_link_url}">Click to view report.</a>'
    message = ""
    for employees in absent_employees:
        message += f"{employees.employee_name} {employees.department} has been marked absent for 7 consecutive days.<br>"
    message += clickable_link
    title = "7 Days Absence Alert"
    subject = "7 Days Absence Alert"
    category = "Report"
    attendance_manager = get_employee_user_id(frappe.db.get_single_value("ONEFM General Setting", "attendance_manager"))
    if not attendance_manager:
        frappe.log_error(title="Attendance Manager user not found. Notification not sent.", message="send_absences_notification")
        return
    recipients = [attendance_manager]
    for user in recipients:
        notification = frappe.new_doc("Notification Log")
        notification.title = title
        notification.subject = subject
        notification.email_content = message
        notification.document_type = "Notification Log"
        notification.for_user = user
        notification.document_name = " "
        notification.category = category
        notification.one_fm_mobile_app = 0
        notification.save(ignore_permissions=True)
        notification.document_name = notification.name
        notification.save(ignore_permissions=True)
        frappe.db.commit()


def send_enrollment_status():
	"""
	Sends a daily email to site supervisors with a list of employees who are not enrolled in face recognition.
	"""
	Employee = DocType("Employee")

	# Fetch employees who are not enrolled
	employees = (
		frappe.qb.from_(Employee)
		.select(
			Employee.name,
			Employee.employee_id,
			Employee.employee_name,
			Employee.site,
			Employee.department,
			Employee.date_of_joining
		)
		.where(
			(Employee.status == "Active") &
			(Employee.attendance_by_timesheet != 1) &
			(Employee.auto_attendance == 0) &
			(Employee.enrolled == 0) &
			(Employee.site.isnotnull()) &
			(Employee.date_of_joining <= today())
		)
	).run(as_dict=True)

	if not employees:
		return

	# Group employees by supervisor
	supervisors = {}
	for emp in employees:
		if not emp.site:
			continue

		site_details = frappe.get_value(
			"Operations Site",
			emp.site,
			["site_supervisor", "site_supervisor_name"],
			as_dict=True
		)

		if not site_details or not site_details.site_supervisor:
			continue

		supervisor_id = site_details.site_supervisor
		supervisor_name = site_details.site_supervisor_name

		supervisor_email = frappe.get_value("Employee", supervisor_id, "user_id")

		if not supervisor_email:
			continue

		if supervisor_email not in supervisors:
			supervisors[supervisor_email] = {
				"name": supervisor_name or frappe.get_value("Employee", supervisor_id, "employee_name"),
				"employees": [],
				"sites": set()
			}

		supervisors[supervisor_email]["employees"].append(emp)
		supervisors[supervisor_email]["sites"].add(emp.site)

	# Send emails
	for email, data in supervisors.items():
		supervisor_name = data["name"]
		employee_list = data["employees"]
		sites = data["sites"]

		subject = _("Pending Face Recognition Enrollment for site(s): {0}").format(", ".join(sites))

		message = frappe.render_template(
			"one_fm/templates/emails/enrollment_status_notification.html",
			{
				"doc": {
					"supervisor_name": supervisor_name,
					"employees": employee_list
				}
			}
		)

		frappe.enqueue(
			sendemail,
			recipients=[email],
			subject=subject,
			content=message,
			is_scheduler_email=True
		)


@frappe.whitelist(allow_guest=True)
def get_experience_types():
    experience_types = frappe.get_all(
        "Experience Type",
        fields=["name"],
        limit_page_length=100
    )
    return experience_types


@frappe.whitelist()
def send_push_notification(employee_id, title, body, data=None):   
    try:
        api.initialize_firebase()
        employee_data = frappe.db.get_value("Employee", {"employee_id": employee_id}, ["fcm_token", "device_os"],as_dict=1)
        if not employee_data:
            employee_data = frappe.db.get_value("Employee", employee_id, ["fcm_token", "device_os"],as_dict=1)
        deviceToken = employee_data.fcm_token
        device_os = employee_data.device_os

        if deviceToken:
            # FCM data values must be strings. Keep the caller's keys, only add
            # url (default /notification) when the caller has not set its own.
            if isinstance(data, string_types):
                data = json.loads(data)
            fcm_data = {
                str(key): "" if value is None else str(value)
                for key, value in (data or {}).items()
            }
            if not fcm_data.get("url"):
                fcm_data["url"] = "/notification"
            message = messaging.Message(
                notification=messaging.Notification(
                    title=title,
                    body=body,
                ),
                token=deviceToken,
                data=fcm_data
            )
            messaging.send(message)
            return True
    except Exception as e:
        frappe.log_error(message=frappe.get_traceback(), title="Error in sending push notification")
        return False

def get_field_with_label(doctype, field_name, value):
    """
    Get the label for a field in a doctype and return it with its value.

    Args:
        doctype (str): Name of the doctype.
        field_name (str): Name of the field.
        value: Value of the field (can be None).

    Returns:
        dict: Dictionary with 'name' (field label or field name if label not found) and 'value' keys.
    """
    try:
        meta = frappe.get_meta(doctype)
        label = meta.get_label(field_name)
        if not label:
            label = field_name  # Fallback to field name if label not found
    except Exception:
        label = field_name  # Fallback if meta or get_label fails
    return {
        "name": label,
        "value": value
    }

def create_process_task(process_name, erp_document, task_description, process_description=None, employee=None, process_owner=None, business_analyst=None, task_type="Project", is_routine_task=0, frequency="", cron_format="", is_automated=0, method=""):
    create_process_if_not_exists(process_name, description=process_description, process_owner=process_owner, business_analyst=business_analyst)
    create_method_if_not_exists(method, erp_document, description=process_description)
    task_type = get_task_type(task_type, is_routine_task)

    if frequency == "Cron" and not cron_format:
        frappe.throw("Please provide a valid cron format for the task frequency.")

    employee_data = frappe.db.get_value("Employee", employee, ["employee_name", "user_id", "department"], as_dict=True)
    employee_name = ""
    employee_user = ""
    department = ""
    if employee_data:
        employee_name = employee_data.employee_name
        employee_user = employee_data.user_id
        department = employee_data.department

    return frappe.get_doc({
        "naming_series": "P-TASK-.YYYY.-",
        "process_name": process_name,
        "is_erp_task": 1,
        "is_automated": is_automated,
        "is_active": 1,
        "erp_document": erp_document,
        "task": task_description,
        "task_type": task_type,
        "frequency": frequency,
        "cron_format": cron_format,
        "repeat_on_day": 0,
        "repeat_on_last_day": 0,
        "hours_per_frequency": 0.0,
        "coordination_needed": "No",
        "employee": employee,
        "employee_name": employee_name,
        "employee_user": employee_user,
        "department": department,
        "start_date": today(),
        "report_frequency": "",
        "doctype": "Process Task",
        "coordination_method": [],
        "repeat_on_days": [],
        "method": method
    }).insert(ignore_permissions=True)

def create_process_if_not_exists(process_name, description=None, process_owner="Administrator", business_analyst="Administrator"):
    if not frappe.db.exists("Process", process_name):
        process_owner = process_owner or "Administrator"
        business_analyst = business_analyst or "Administrator"

        process_owner_name = "Administrator" if process_owner == "Administrator" else frappe.db.get_value("User", process_owner, "full_name")
        business_analyst_name = "Administrator" if business_analyst == "Administrator" else frappe.db.get_value("User", business_analyst, "full_name")

        frappe.get_doc({
            "process_name": process_name,
            "description": description or process_name,
            "doctype": "Process",
            "process_owner": process_owner,
            "process_owner_name": process_owner_name,
        }).insert(ignore_permissions=True)

def create_method_if_not_exists(method, document_type, description=None):
    if method and not frappe.db.exists("Method", method):
        frappe.get_doc({
            "method": method,
            "description": description or method,
            "document_type": document_type,
            "doctype": "Method"
        }).insert(ignore_permissions=True)

ALLOWED_TASK_TYPES = {"Action", "Process", "Project", "Routine"}
FALLBACK_TASK_TYPE = "Project"

def get_task_type(task_type="Project", is_routine_task=0):
    if task_type not in ALLOWED_TASK_TYPES:
        task_type = FALLBACK_TASK_TYPE

    if not frappe.db.exists("Task Type", task_type):
        doc = frappe.get_doc({
            "name": task_type,
            "is_routine_task": is_routine_task,
            "doctype": "Task Type"
        }).insert(ignore_permissions=True)
        return doc.name
    return task_type


COMPARABLE_FIELDTYPES = {"Date", "Datetime", "Int", "Float", "Currency", "Percent", "Duration"}
ALWAYS_COMPARABLE = {"name", "modified", "creation"}

def is_comparable_field(doctype, sort_field):
    if sort_field in ALWAYS_COMPARABLE:
        return True
    field_meta = frappe.get_meta(doctype).get_field(sort_field)
    return field_meta and field_meta.fieldtype in COMPARABLE_FIELDTYPES


@frappe.whitelist()
def get_next(doctype, value, prev, filters=None, sort_order="desc", sort_field="modified"):
    prev = int(prev)
    if not filters:
        filters = []
    if isinstance(filters, str):
        filters = json.loads(filters)

    condition = ">" if sort_order.lower() == "asc" else "<"
    if prev:
        sort_order = "asc" if sort_order.lower() == "desc" else "desc"
        condition = "<" if condition == ">" else ">"

    if not is_comparable_field(doctype, sort_field):
        current_value = frappe.db.get_value(doctype, value, sort_field)
        current_modified = frappe.db.get_value(doctype, value, "modified")

        res = frappe.get_list(
            doctype,
            fields=["name"],
            filters=filters + [
                [doctype, sort_field, "=", current_value],
                [doctype, "modified", condition, current_modified]
            ],
            order_by=f"`tab{doctype}`.modified {sort_order}",
            limit_page_length=1,
            as_list=True,
        )

        if not res:
            res = frappe.get_list(
                doctype,
                fields=["name"],
                filters=filters + [[doctype, sort_field, condition, current_value]],
                order_by=f"`tab{doctype}`.{sort_field} {sort_order}, `tab{doctype}`.modified {sort_order}",
                limit_page_length=1,
                as_list=True,
            )
    else:
        res = frappe.get_list(
            doctype,
            fields=["name"],
            filters=filters + [[doctype, sort_field, condition, frappe.db.get_value(doctype, value, sort_field)]],
            order_by=f"`tab{doctype}`.{sort_field} {sort_order}",
            limit_page_length=1,
            as_list=True,
        )

    if not res:
        frappe.msgprint(_("No further records"))
        return None
    return res[0][0]
@frappe.whitelist()
@frappe.read_only()
def get_sibling_counts(doctype: str, name: str, items: list | str | None = None):
    from frappe.desk.notifications import _get_linked_document_counts, get_external_links
    
    doc = frappe.get_doc(doctype, name)
    doc.check_permission()
    
    # We are getting siblings linked by candidate_country_process
    # So we want to count where the sibling's candidate_country_process == doc.candidate_country_process
    
    links = doc.meta.get_dashboard_data()
    import json
    if items is None:
        items = []
        for group in links.transactions:
            items.extend(group.get("items"))
    if not isinstance(items, list):
        items = json.loads(items)
        
    out = {
        "external_links_found": [],
        "internal_links_found": [],
    }
    
    ccp_name = getattr(doc, "candidate_country_process", None)
    
    for d in items:
        # custom count logic for siblings
        try:
            if d == "Candidate Country Process":
                # The CCP has no candidate_country_process field pointing to itself;
                # it's the parent we're already linked to, so count is just 1.
                filters = {"name": ccp_name} if ccp_name else {"name": "invalid"}
            elif d == "Job Applicant":
                # The arrival links its Job Applicant directly, so the count is just that one record.
                filters = {"name": getattr(doc, "job_applicant", None) or "invalid"}
            else:
                filters = {"candidate_country_process": ccp_name} if ccp_name else {"name": "invalid"}
            docs = frappe.get_list(d, filters=filters, limit=100, distinct=True, ignore_ifnull=True)
            total_count = len(docs)
            out["external_links_found"].append({"doctype": d, "count": total_count, "open_count": 0})
        except Exception as e:
            out["external_links_found"].append({"doctype": d, "open_count": 0, "count": 0})
            
    return {"count": out}
