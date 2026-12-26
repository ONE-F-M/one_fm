from urllib.parse import urlencode

import frappe
from frappe import _
from one_fm.one_fm.doctype.magic_link.magic_link import get_linked_job_applicant, send_magic_link

def get_context(context):
    magic_link = frappe.form_dict.magic_link
    get_linked_job_applicant(magic_link, 'Job Applicant')
    frappe.flags.redirect_location = "/magic_link?" + urlencode({"magic_link": magic_link})
    raise frappe.Redirect

@frappe.whitelist()
def send_applicant_doc_magic_link(job_applicant, applicant_name, designation, notify=True):
    '''
        Method used to send the magic Link for Get More Details from the Job Applicant
        args:
            job_applicant: ID of the Job Applicant
            applicant_name: Name of the applicant
            designation: Designation applied
    '''
    applicant_email = frappe.db.get_value('Job Applicant', job_applicant, 'one_fm_email_id')
    # Check applicant have an email id or not
    if applicant_email:
        # Email Magic Link to the Applicant
        subject = "Fill More Details"
        url_prefix = "/applicant_docs?magic_link="
        msg = "<b>Please fill more information like your passport detail by clicking on the magic link below</b>\
            <br/>Applicant ID: {0}<br/>Applicant Name: {1}<br/>Designation: {2}</br>".format(job_applicant, applicant_name, designation)
        send_magic_link('Job Applicant', job_applicant, 'Job Applicant', [applicant_email], url_prefix, msg, subject, notify=notify)
    else:
        frappe.throw(_("No Email ID found for the Job Applicant"))
