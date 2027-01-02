# -*- coding: utf-8 -*-
# encoding: utf-8
from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.utils import today, add_days, get_url, cstr, getdate,nowdate
from frappe.integrations.offsite_backup_utils import get_latest_backup_file, send_email, validate_file_size, get_chunk_site
from one_fm.api.notification import create_notification_log
from frappe.utils.user import get_users_with_role
import json
import pandas as pd

@frappe.whitelist()
def employee_grade_validate(doc, method):
    if doc.default_salary_structure:
        exists_in_list = False
        if doc.salary_structures:
            for salary_structure in doc.salary_structures:
                if salary_structure.salary_structure == doc.default_salary_structure:
                    exists_in_list = True
        if not exists_in_list:
            salary_structures = doc.append('salary_structures')
            salary_structures.salary_structure = doc.default_salary_structure

@frappe.whitelist()
def get_salary_structure_list(doctype, txt, searchfield, start, page_len, filters):
    if filters.get('employee_grade'):
        query = """
            select
                ss.salary_structure
            from
                `tabEmployee Grade` eg, `tabEmployee Grade Salary Structure` ss
            where
                ss.parent=eg.name and eg.name=%(employee_grade)s and ss.salary_structure like %(txt)s
        """
        return frappe.db.sql(query,
            {
                'employee_grade': filters.get("employee_grade"),
                'start': start,
                'page_len': page_len,
                'txt': "%%%s%%" % txt
            }
        )
    else:
        return frappe.db.sql("""select name from `tabSalary Structure` where name like %(txt)s""",
            {
                'start': start,
                'page_len': page_len,
                'txt': "%%%s%%" % txt
            }
        )

# def deleteNotification():
#     docs = frappe.db.get_list('Notification Log')
#     for doc in docs:
#         frappe.delete_doc("Notification Log", doc.name, ignore_permissions=True)
#         print("Done")


@frappe.whitelist()
def check_mendatory_fields_for_grd_and_recruiter(doc,method):
    """
    This Method is checking the roles accessing Job Applicant document
    and setting the mendatory fields for each role based upon their selections.

    """
    roles = frappe.get_roles(frappe.session.user)
    if "Government Relations Operator" in roles:
        if doc.one_fm_has_issue == "No":
            validate_mendatory_fields_for_grd(doc)

        if doc.one_fm_has_issue == "Yes":
            validate_mendatory_fields_for_grd(doc) # set mendatory fields by grd even if there is issue in transfer
            if not doc.one_fm_type_of_issues:
                frappe.throw("Set The Type of Transfer issue before saving")
    if "Recruiter" or "Senior Recruiter" in roles:
        if doc.one_fm_is_transferable == "Yes" and doc.one_fm_have_a_valid_visa_in_kuwait == 1:
            validate_mendatory_fields_for_recruiter(doc)
        if doc.one_fm_is_transferable == "Yes" and doc.one_fm_have_a_valid_visa_in_kuwait == 0:
            frappe.throw("Visa and Residency Details are required First.")



def validate_mendatory_fields_for_grd(doc):
    """
        Check all the mendatory fields are set by grd
    """
    field_list = [{'Trade Name in Arabic':'one_fm_previous_company_trade_name_in_arabic'},{'Signatory Name':'one_fm_signatory_name'}]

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


def validate_mendatory_fields_for_recruiter(doc):
    """
        Check all the mendatory fields are set by Recruiter if Applicant wants to transfer
    """
    visa = frappe.get_doc('Visa Type',doc.one_fm_visa_type)
    if visa.has_previous_job:
        field_list = [{'CIVIL ID':'one_fm_cid_number'}, {'Date of Birth':'one_fm_date_of_birth'},
            {'Gender':'one_fm_gender'}, {'Religion':'one_fm_religion'},
            {'Nationality':'one_fm_nationality'}, {'Previous Designation':'one_fm_previous_designation'},
            {'Passport Number':'one_fm_passport_number'}, {'What is Your Highest Educational Qualification':'one_fm_educational_qualification'},
            {'Marital Status':'one_fm_marital_status'}, {'Previous Work Permit Salary':'one_fm_work_permit_salary'}]

    if not visa.has_previous_job:
        field_list = [{'CIVIL ID':'one_fm_cid_number'}, {'Date of Birth':'one_fm_date_of_birth'},
            {'Gender':'one_fm_gender'}, {'Religion':'one_fm_religion'},
            {'Nationality':'one_fm_nationality'},{'Passport Number':'one_fm_passport_number'},
            {'What is Your Highest Educational Qualification':'one_fm_educational_qualification'},
            {'Marital Status':'one_fm_marital_status'}]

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


def validate_file(doc,ev):
    if not doc.file_url:
        doc.file_url=doc.write_file()

@frappe.whitelist()
def get_signatory_name(parent,name):
    """
    This method fetching all Autorized Signatory based on the New PAM file selection in job applicant
    """
    names=[]
    names.append(' ')
    if parent and name:
        doc = frappe.get_doc('PAM Authorized Signatory List',{'pam_file_name':parent})
        if doc:
            for pas in doc.authorized_signatory:
                if pas.authorized_signatory_name_arabic:
                    names.append(pas.authorized_signatory_name_arabic)
        elif not doc:
            frappe.throw("PAM File Number Has No PAM Authorized Signatory List")
    return names,doc.name

@frappe.whitelist()
def get_signatory_name_erf_file(parent,name):
    """
    This method fetching all Autorized Signatory based on the PAM file selection in erf
    """

    names=[]
    names.append(' ')
    if parent and name:
        doc = frappe.get_doc('PAM Authorized Signatory List',{'pam_file_number':parent})
        if doc:
            for pas in doc.authorized_signatory:
                if pas.authorized_signatory_name_arabic:
                    names.append(pas.authorized_signatory_name_arabic)
        elif not doc:
            frappe.throw("PAM File Number Has No PAM Authorized Signatory List")
    return names,doc.name

@frappe.whitelist()
def notify_supervisor_change_file_number(name):
    job_Applicant = frappe.get_doc('Job Applicant',name)
    grd_supervisor = frappe.db.get_single_value('HR Settings','default_grd_supervisor')
    page_link = get_url(job_Applicant.get_url())
    subject = _("You Are Requested to Change/Approve New PAM File Number for Applicant with Civil ID:{0} ").format(job_Applicant.one_fm_cid_number)
    message = "<p>Kindly, you are requested to Change the PAM File Number for Job Applicant: {0}  <a href='{1}'></a></p>".format(job_Applicant.name,page_link)
    create_notification_log(subject, message, [grd_supervisor], job_Applicant)

@frappe.whitelist()
def notify_supervisor_change_pam_designation(name):
    job_Applicant = frappe.get_doc('Job Applicant',name)
    grd_supervisor = frappe.db.get_single_value('HR Settings','default_grd_supervisor')
    page_link = get_url(job_Applicant.get_url())
    subject = _("You Are Requested to Change/Approve New PAM Designation for Applicant with Civil ID:{0} ").format(job_Applicant.one_fm_cid_number)
    message = "<p>Kindly, you are requested to Change the PAM Designation for Job Applicant: {0}  <a href='{1}'></a></p>".format(job_Applicant.name,page_link)
    create_notification_log(subject, message, [grd_supervisor], job_Applicant)

@frappe.whitelist()
def notify_operator_with_supervisor_response(name):
    """This method will notify Government Relations Operator with GRD supervisor response (Accept/Reject) on the PAM Number - PAM Desigantion changes for solving internal tp issues"""
    job_Applicant = frappe.get_doc('Job Applicant',name)
    grd_operator = frappe.db.get_single_value('HR Settings','default_grd_operator_transfer')
    if job_Applicant.accept_changes == 1 and job_Applicant.reject_changes == 0:
        page_link = get_url(job_Applicant.get_url())
        subject = _("Supervisor Accepted Your Changes in Job Applicant")
        message = "<p>Kindly, you are requested to mark (no internal issues) box for Job Applicant: {0} and check if candidate has external issues while transfering  <a href='{1}'></a></p>".format(job_Applicant.name,page_link)
        create_notification_log(subject, message, [grd_operator], job_Applicant)
    if job_Applicant.accept_changes == 0 and job_Applicant.reject_changes == 1:
        page_link = get_url(job_Applicant.get_url())
        subject = _("Supervisor Rejected Your Changes in Job Applicant and Provide Suggested Changes")
        message = "<p>Kindly, you are requested to Check Suggestions box for Job Applicant: {0} and check if candidate has external issues while transfering  <a href='{1}'></a></p>".format(job_Applicant.name,page_link)
        create_notification_log(subject, message, [grd_operator], job_Applicant)

@frappe.whitelist()
def create_role_if_not_exists(roles, desk_access=True):
	'''
		Method is used to create Role.
		args:
			roles: list of Name of the Role, Text
			desk_access: Boolean for Desk Access
	'''
	if not isinstance(roles, list):
		roles = json.loads(roles)
	for role in roles:
		if not frappe.db.exists("Role", {"role_name": role}):
			doc = frappe.new_doc("Role")
			doc.update({
				"role_name": role,
				"desk_access": desk_access
			})
			doc.insert(ignore_permissions=True)

@frappe.whitelist()
def create_post_schedule(my_date=today()):
	'''
		Method to create Post Schedule for the Operations Post,
		Get all the Operations Post for Project which is having contracts with end_date >= my_date
	'''
	user_roles = frappe.get_roles(frappe.session.user)
	if 'System Manager' in user_roles:
		query = """
			select
				op.name as op_name, cs.end_date as contract_end_date, op.project, cs.name as contract
			from
				`tabOperations Post` op, `tabContracts` cs
			where
				op.project=cs.project and cs.end_date >= '{0}' and cs.workflow_state = 'Active'
		"""
		operations_post_list = frappe.db.sql(query.format(getdate(my_date)), as_dict=True)
		if operations_post_list and len(operations_post_list) > 0:
			frappe.enqueue(enqueue_op_list, operations_post_list=operations_post_list, is_async=True, queue="long")

def enqueue_op_list(operations_post_list):
	project_contract = {}
	for operations_post in operations_post_list:
		frappe.enqueue(enqueue_contracts_date, operations_post=operations_post, is_async=True, queue="long")

def enqueue_contracts_date(operations_post):
	for date in pd.date_range(today(), operations_post.contract_end_date):
		sch = frappe.new_doc("Post Schedule")
		sch.post = operations_post.name
		sch.date = cstr(date.date())
		sch.save()


def attach_abbreviation_to_roles():
    list_of_roles = frappe.db.get_list("Operations Role", {"post_abbrv": ["=", ""]})
    if list_of_roles:
        for role_name in list_of_roles:
            role = frappe.get_doc("Operations Role", role_name)
            name = str(role.post_name).split()
            if len(name) == 1:
                role.post_abbrv = str(name[0][0:2]).upper()
            elif len(name) > 1:
                post_abbrv = ""
                for ind, val in enumerate(name):
                    if ind == (len(name) - 1):
                        try:
                            last_val = int(val)
                            post_abbrv += f" {str(last_val)}"
                        except:
                            post_abbrv += val[0].upper()
                    else:
                        post_abbrv += val[0].upper()
                role.post_abbrv = post_abbrv
            role.save(ignore_permissions=True)
            frappe.db.commit()


@frappe.whitelist()
def validate_store_keeper_project_supervisor_roles(doc):
    try:
        doc = json.loads(doc)
        user = frappe.session.user
        user_emp = frappe.db.get_value("Employee", {"user_id": user}, "name")
        roles_check = "Warehouse Supervisor" in frappe.get_roles()
        if doc["doctype"] == "Purchase Order":
            if "set_warehouse" in doc.keys():
                if doc["set_warehouse"]:
                    warehouse_manager = frappe.db.get_value("Warehouse", doc["set_warehouse"], "one_fm_store_keeper")
                    if warehouse_manager:
                        emp = frappe.db.get_value("Employee", warehouse_manager, "name")
                        return emp == user_emp
                    
            if "project" in doc.keys():
                if doc["project"]:
                    project_manager = frappe.db.get_value("Project", doc["project"], "project_manager")
                    if project_manager:
                        return project_manager == user_emp
                       
            return roles_check
        return False
    except Exception as e:
        frappe.log_error(message=str(e), title="Validate Purchase Order(store keeper)")
        return False
   

@frappe.whitelist()
def has_linked_schedules(field,value):
    """
        Returns true if there are linked  employee schedules for days after today 
    """
    today = getdate()
    if field not in ['Operations Site','Operations Shift']:
        return False
    doctype_field_dict = {
        'Operations Site':'site',
        'Operations Shift':'shift'
    }
    doctype_field = doctype_field_dict.get(field)
    if not doctype_field:
        return False
    
    employee_schedules = frappe.db.exists("Employee Schedule",{doctype_field:value,'date':['>',today]})
    return True if bool(employee_schedules) else False


@frappe.whitelist(methods=["POST"])
def delete_linked_schedules(field: str, value: str):
    """Delete the future schedules of an Operations Site or Operations Shift the user may edit."""
    if field not in ['Operations Site','Operations Shift']:
        return False
    frappe.has_permission(field, "write", value, throw=True)
    doctype_field_dict = {
        'Operations Site':'site',
        'Operations Shift':'shift'
    }
    doctype_field = doctype_field_dict.get(field)
    frappe.db.delete("Employee Schedule", {doctype_field: value, "date": [">", nowdate()]})
