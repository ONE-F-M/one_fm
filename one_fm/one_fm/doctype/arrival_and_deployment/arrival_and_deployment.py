# -*- coding: utf-8 -*-
# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

import calendar
import datetime
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

# Final states meaning the candidate arrived; both set the Candidate Country Process to Joined
ARRIVED_STATES = ("Arrived", "Joined")
ARRIVING_STATES = ("Onboarding Confirmed", "Pick Up Arranged", "Pending Support Departments")
# Submitted to onboarding and not yet arrived; these keep the Candidate Country Process at Arriving
SUBMITTED_STATES = ("Pending Onboarding", *ARRIVING_STATES)
BULK_EMAILS_SCRIPT = "Arrival - Bulk Emails"


class ArrivalandDeployment(Document):
    pass


@frappe.whitelist(methods=["POST"])
def bulk_submit_to_onboarding(names: str):
    """Complete the Submit to Onboarding task of each selected arrival, then email each Onboarding Officer pair once."""
    frappe.has_permission("Arrival and Deployment", "write", throw=True)
    rules = bulk_email_rules()
    arrivals = apply_bulk_workflow(names, "Submit to Onboarding")
    rules["send_onboarding_emails"](arrivals, frappe.session.user)


@frappe.whitelist(methods=["POST"])
def bulk_confirm_onboarding(names: str):
    """Complete the Confirm Onboarding task of each selected arrival, then email each Transportation Manager once."""
    frappe.has_permission("Arrival and Deployment", "write", throw=True)
    rules = bulk_email_rules()
    arrivals = apply_bulk_workflow(names, "Confirm Onboarding")
    rules["send_pickup_emails"](arrivals)


def bulk_email_rules():
    """The grouped email functions of the site's "Arrival - Bulk Emails" Server Script."""
    from one_fm.one_fm.processa_rules import site_rules

    rules = site_rules(BULK_EMAILS_SCRIPT)
    if rules is None:
        frappe.throw(
            _("Server Script {0} is missing. Import its process configuration.").format(BULK_EMAILS_SCRIPT)
        )
    return rules


@frappe.whitelist(methods=["POST"])
def bulk_attach_ticket(names: str, file_url: str):
    """Attach one uploaded ticket to every selected arrival that is still in Draft or Pending Onboarding."""
    frappe.has_permission("Arrival and Deployment", "write", throw=True)
    ticket = frappe.get_doc("File", {"file_url": file_url})
    ticket.check_permission("read")

    refused = []
    for name in frappe.parse_json(names):
        arrival = frappe.get_doc("Arrival and Deployment", name)
        arrival.check_permission("write")
        if arrival.get("workflow_state") not in ("Draft", "Pending Onboarding"):
            refused.append(name)
            continue
        ticket.create_attachment_copy(arrival.doctype, arrival.name, "ticket_attachment")
        arrival.ticket_attachment = ticket.file_url
        arrival.save()

    if refused:
        frappe.msgprint(
            _("The ticket was not attached to {0}, because they are past Pending Onboarding.").format(
                ", ".join(refused)
            ),
            indicator="orange",
        )


def apply_bulk_workflow(names, action):
    """Take the action on each selected arrival's waiting Processa task, report the ones that could not move, and return the moved ones."""
    moved, failures = [], []
    for name in frappe.parse_json(names):
        frappe.db.savepoint("arrival_bulk")
        messages_before = list(frappe.local.message_log)
        try:
            complete_processa_task(name, action)
            moved.append(frappe.get_doc("Arrival and Deployment", name))
        except (frappe.ValidationError, frappe.PermissionError) as e:
            frappe.db.rollback(save_point="arrival_bulk")
            frappe.local.message_log = messages_before
            failures.append(f"{name}: {e}")

    if failures:
        frappe.msgprint(
            _("These arrivals could not {0}:").format(action) + "<br>" + "<br>".join(failures),
            title=_(action),
            indicator="orange",
        )
    return moved


def complete_processa_task(name, action):
    """Complete the arrival's waiting Arrival and Deployment Lifecycle task that offers the action.

    The process checks the arrival and may hand the task straight back (a missing Arrival
    Date, say): that arrival has not moved, so it is reported as not moved.
    """
    from processa.api.instances import complete_task

    instance = frappe.db.get_value(
        "BPMN Process Instance",
        {"context_doctype": "Arrival and Deployment", "context_docname": name, "status": "Active"},
        "name",
    )
    if not instance:
        frappe.throw(_("no running Arrival and Deployment process"))

    task = next(
        (
            row
            for row in frappe.get_doc("BPMN Process Instance", instance).active_tasks
            if row.status == "Waiting" and action in (row.task_actions or "")
        ),
        None,
    )
    if not task:
        frappe.throw(_("it is not waiting for {0}").format(_(action)))

    state_before = frappe.db.get_value("Arrival and Deployment", name, "workflow_state")
    messages_before = len(frappe.local.message_log)
    complete_task(instance, task.task_id, frappe.as_json({"action": action}))
    if frappe.db.get_value("Arrival and Deployment", name, "workflow_state") == state_before:
        shown = [frappe.parse_json(m).get("message") if isinstance(m, str) else m.get("message")
            for m in frappe.local.message_log[messages_before:]]
        frappe.throw(" ".join(str(m) for m in shown if m) or _("the process sent it back"))


def send_arrivals_email(recipients, cc, subject, intro, arrivals, sent_by=None):
    """Send one email listing the arrivals, with a table per arrival date."""
    if not recipients:
        return
    sender = get_email_sender(sent_by)
    review = _("Please review the {0} and prepare accordingly.").format(
        f'<a href="{get_arrivals_list_url(arrivals)}">{_("Arrival and Deployment Documents")}</a>'
    )
    frappe.sendmail(
        recipients=recipients,
        cc=cc,
        sender=sender.sender,
        reply_to=sender.reply_to,
        subject=subject,
        message=f"<p>{intro}</p>{build_arrivals_tables(arrivals)}<p>{review}</p>{sender.assigned_by}",
    )


def get_arrivals_list_url(arrivals):
    """The Arrival and Deployment list, filtered to the arrivals in the email."""
    return "/app/arrival-and-deployment?" + urlencode(
        {"name": frappe.as_json(["in", [arrival.name for arrival in arrivals]], indent=None)}
    )


def build_arrivals_tables(arrivals):
    """One HTML table per arrival date, with the candidate details Onboarding and Transportation use and a link to each arrival."""
    from frappe.utils import escape_html, formatdate

    groups = {}
    for arrival in arrivals:
        groups.setdefault(getdate(arrival.arrival_date) if arrival.arrival_date else None, []).append(arrival)

    headers = [
        _("S.No"), _("Arrival and Deployment"), _("Job Applicant"), _("Hiring Type"), _("Agency"), _("Department"), _("Designation"),
        _("Candidate Name"), _("Nationality"), _("Gender"), _("DOB"), _("Passport #"),
    ]
    cell = 'style="border:1px solid #ccc;padding:4px 8px"'
    tables = []
    for arrival_date, group in sorted(groups.items(), key=lambda item: (item[0] is None, item[0] or datetime.date.min)):
        heading = format_arrival_date(arrival_date)
        rows = []
        for idx, arrival in enumerate(group, start=1):
            hiring_type = arrival.hiring_type or get_hiring_type(arrival.candidate_country_process)
            values = [
                idx,
                arrival.job_applicant,
                _(hiring_type) if hiring_type else "",
                arrival.agency_name,
                arrival.department,
                arrival.designation,
                arrival.candidate_name,
                arrival.nationality,
                arrival.gender,
                formatdate(arrival.date_of_birth) if arrival.date_of_birth else "",
                arrival.passport_number,
            ]
            cells = [f"<td {cell}>{escape_html(str(v or ''))}</td>" for v in values]
            cells.insert(
                1,
                f'<td {cell}><a href="/app/arrival-and-deployment/{arrival.name}">{escape_html(arrival.name or "")}</a></td>',
            )
            rows.append("<tr>" + "".join(cells) + "</tr>")
        header_row = "<tr>" + "".join(f"<th {cell}>{h}</th>" for h in headers) + "</tr>"
        tables.append(
            f"<p><b>{_('Arrival Date')}:</b> {escape_html(heading)}</p>"
            f'<table style="border-collapse:collapse">{header_row}{"".join(rows)}</table>'
        )
    return "".join(tables)


def format_arrival_date(arrival_date):
    """The arrival date as it reads in the emails, e.g. 25th May 2023."""
    if not arrival_date:
        return _("TBD")
    date = getdate(arrival_date)
    if 11 <= date.day % 100 <= 13 or date.day % 10 not in (1, 2, 3):
        day = _("{0}th").format(date.day)
    elif date.day % 10 == 1:
        day = _("{0}st").format(date.day)
    elif date.day % 10 == 2:
        day = _("{0}nd").format(date.day)
    else:
        day = _("{0}rd").format(date.day)
    return f"{day} {_(calendar.month_name[date.month])} {date.year}"


def get_email_sender(user=None):
    """The sender (the arrival's Recruiter, else whoever is acting): name on the outgoing address, email for replies, and who assigned the arrival ticket."""
    from frappe.email.doctype.email_account.email_account import EmailAccount
    from frappe.utils import escape_html, get_formatted_email

    user = user or frappe.session.user
    full_name, email = frappe.db.get_value("User", user, ["full_name", "email"])
    account = EmailAccount.find_default_outgoing()

    return frappe._dict(
        sender=get_formatted_email(user, mail=account.email_id) if account else None,
        reply_to=email,
        assigned_by=f"<p>{_('Arrival ticket was assigned by {0}.').format(escape_html(full_name or user))}</p>",
    )


def get_hiring_type(candidate_country_process):
    """Overseas when the arrival comes from a Candidate Country Process, else Local."""
    return "Overseas" if candidate_country_process else "Local"


def get_job_applicant_designation(job_applicant):
    """The Job Applicant's Designation, or its One FM Designation when that is the only one filled."""
    row = job_applicant and frappe.db.get_value(
        "Job Applicant", job_applicant, ["designation", "one_fm_designation"], as_dict=True
    )
    if not row:
        return None
    return row.designation or row.one_fm_designation


def get_onboarding_mailbox():
    """The onboarding mailbox from Hiring Settings."""
    return frappe.db.get_value(
        "Arrival Department Email", {"parenttype": "Hiring Settings", "department": "Onboarding"}, "email"
    )


def has_permission(doc, ptype=None, user=None, **kwargs):
    """
    Transportation Manager gets a real read/write grant on Arrival and Deployment
    (see the DocType's own permissions, restricted to workflow_state via permlevel)
    so confirm_arrival() no longer needs ignore_permissions -- but only scoped to
    records where they're the assigned transportation contact. Without this hook,
    that plain role-permission grant would let every Transportation Manager read
    and write every candidate's record company-wide, not just the ones assigned
    to them.

    Every other role with real access here (System Manager, HR Manager, HR User,
    Recruitment Manager, Recruiter, Senior Recruiter, Interviewer) already has
    unrestricted doctype-level access and is unaffected -- this hook only narrows
    things down for Transportation Manager specifically.
    """
    user = user or frappe.session.user
    if user == "Administrator":
        return None

    roles = frappe.get_roles(user)
    if ptype == "delete" and doc.get("workflow_state") in ARRIVED_STATES + ("Did Not Arrive",):
        # Recruiters delete wrong arrivals, not finished ones: those already set the CCP to Joined or Did Not Arrive
        if not {"System Manager", "HR Manager", "Recruitment Manager"} & set(roles):
            return False

    if "Transportation Manager" not in roles:
        return None

    if any(role in roles for role in (
        "System Manager", "HR Manager", "HR User", "Recruitment Manager",
        "Recruiter", "Senior Recruiter", "Interviewer",
    )):
        return None

    if doc.get("transportation_manager") == user:
        return None

    return False



