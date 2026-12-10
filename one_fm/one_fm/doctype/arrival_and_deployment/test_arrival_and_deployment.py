# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import json
import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.candidate_country_process.test_candidate_country_process_processa_rules import (
	patch_ccp_rules,
)


def setUpModule():
	global CCP_RULES
	CCP_RULES = patch_ccp_rules()
	CCP_RULES.start()


def tearDownModule():
	CCP_RULES.stop()


# The two map scripts and the three site Server Scripts, as saved on the site.
SCRIPTS = {
	"Arrival - Set Recruiter": r'''# The Recruiter owns the Submit to Onboarding task. An arrival made from a Candidate Country Process has no
# Recruiter yet, so the user who created it becomes the Recruiter.
if not doc.recruiter and doc.owner not in ("Administrator", "Guest"):
	frappe.db.set_value("Arrival and Deployment", doc.name, "recruiter", doc.owner, update_modified=False)
''',
	"Arrival - Bulk Emails": r'''# Rules for the grouped emails the Arrival and Deployment list buttons send. The buttons call these functions
# through one_fm.one_fm.processa_rules.site_rules after the map has moved each arrival; this script takes no map step.
from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import get_onboarding_mailbox, send_arrivals_email


def send_onboarding_emails(arrivals, sent_by):
	"""Submit to Onboarding: one email per Onboarding Officer pair, listing their arrivals."""
	groups = {}
	for arrival in arrivals:
		key = (arrival.onboarding_officer, arrival.second_onboarding_officer, arrival.email_onboarding_mailbox)
		groups.setdefault(key, []).append(arrival)

	for (officer, second_officer, copy_mailbox), group in groups.items():
		recipients = []
		for user in (officer, second_officer):
			email = user and frappe.db.get_value("User", user, "email")
			if email:
				recipients.append(email)
		send_arrivals_email(
			recipients=recipients,
			cc=get_onboarding_mailbox() if copy_mailbox else None,
			subject=frappe._("New Arrivals Ready for Onboarding: {0} candidates").format(len(group)),
			intro=frappe._("Dear Onboarding Team,<br>Find new arrival details for the following candidates:"),
			arrivals=group,
			sent_by=sent_by,
		)


def send_pickup_emails(arrivals):
	"""Confirm Onboarding: one email per Transportation Manager and Recruiter, listing the pickups to arrange."""
	groups = {}
	for arrival in arrivals:
		if arrival.transportation_manager:
			groups.setdefault((arrival.transportation_manager, arrival.recruiter), []).append(arrival)

	for (transportation_manager, recruiter), group in groups.items():
		send_arrivals_email(
			recipients=[frappe.db.get_value("User", transportation_manager, "email")],
			cc=None,
			subject=frappe._("Airport Pickups to Arrange: {0} arrivals").format(len(group)),
			intro=frappe._("Dear {0},<br>Kindly arrange the airport pickup for the following arrivals:").format(
				frappe.db.get_value("User", transportation_manager, "full_name")
			),
			arrivals=group,
			sent_by=recruiter,
		)
''',
	"Arrival v3 - Validate": r'''# Site Server Script (not part of the map). Type DocType Event, reference doctype Arrival and Deployment, event Before Save. Copied from BA (2026-11-18 12:29:09.458733).
# Replaces the Arrival and Deployment controller validate(): who may move the state, what must be filled first,
# the plain Status, designation, hiring type, department and the Candidate Country Process tracker row.
CCP = "Candidate Country Process"
DETAILS = "Candidate Country Process Details"
ARRIVING = ("Onboarding Confirmed", "Pick Up Arranged", "Pending Support Departments")
ARRIVED = ("Arrived", "Joined")
state = doc.get("workflow_state")
ccp = doc.candidate_country_process

# 1. Designation (the Job Applicant's Designation, else its One FM Designation) and hiring type
designation = None
if doc.job_applicant:
    ja = frappe.db.get_value("Job Applicant", doc.job_applicant, ["designation", "one_fm_designation"], as_dict=True)
    if ja:
        designation = ja.designation or ja.one_fm_designation
doc.designation = designation
doc.hiring_type = "Overseas" if ccp else "Local"

# 2. Who may move the state (the Workflow buttons check this too)
if doc.has_value_changed("workflow_state") and frappe.session.user != "Administrator":
    roles = frappe.get_all("Has Role", filters={"parent": frappe.session.user, "parenttype": "User"}, pluck="role")
    if "System Manager" not in roles:
        if state == "Onboarding Confirmed" and "Onboarding Officer" not in roles and "Recruiter" not in roles:
            frappe.throw("Only the Onboarding Officer or the Recruiter can confirm onboarding.")
        if state == "Pick Up Arranged" and "Transportation Manager" not in roles:
            frappe.throw("Only the Transportation Manager can arrange the pickup.")
        if state in ("Arrived", "Did Not Arrive"):
            needed = "Transportation Manager" if ccp else "Onboarding Officer"
            if needed not in roles and "Recruiter" not in roles:
                frappe.throw("Only the " + needed + " or the Recruiter can mark whether the candidate arrived.")

# 3. What must be filled before the step
if state == "Onboarding Confirmed" and ccp and not doc.transportation_manager:
    frappe.throw("Please fill in the Transportation Manager before confirming onboarding.")
if state == "Pending Onboarding":
    if not doc.arrival_date:
        frappe.throw("Please ensure Arrival Date is filled before submitting to Onboarding.")
    if ccp and not doc.ticket_attachment:
        frappe.throw("Please attach the Ticket for Overseas hires before submitting to Onboarding.")
    # Changed from BA: the map gives the Confirm Onboarding task to this field
    if not doc.onboarding_officer:
        frappe.throw("Please fill in the Onboarding Officer before submitting to Onboarding.")

# 4. The plain Status follows the workflow state (Draft and Pending Onboarding stay as they are)
if state in ARRIVING:
    doc.status = "Arriving"
elif state in ARRIVED:
    doc.status = "Joined"
elif state == "Did Not Arrive":
    doc.status = "Did Not Arrive"

# 5. The department on the Candidate Country Process wins
ccp_department = frappe.db.get_value(CCP, ccp, "department") if ccp else None
doc.department = ccp_department or doc.department

# 6. Candidate Country Process tracker row "Arrival & Deployment"
if ccp:
    rows = frappe.get_all(DETAILS, filters={"parent": ccp, "process_name": "Arrival & Deployment"}, pluck="name", limit=1)
    if rows:
        sync_status = doc.status
        if state in ARRIVED:
            sync_status = "Joined"
        elif state == "Did Not Arrive":
            sync_status = "Did Not Arrive"
        updates = {"status": sync_status}
        if doc.arrival_date:
            updates["actual_date"] = doc.arrival_date
        frappe.db.set_value(DETAILS, rows[0], updates, update_modified=True)
''',
	"Arrival v3 - After Save": r'''# Site Server Script (not part of the map). Type DocType Event, reference doctype Arrival and Deployment, event After Save. Copied from BA (2026-11-18 12:29:09.818401).
# Replaces the Arrival and Deployment controller on_update(). The map gives the Onboarding Officer and the
# Transportation Manager their tasks; this script closes old assignments, sets the Candidate Country Process status,
# refreshes its plan and sends the emails.
CCP = "Candidate Country Process"
ARRIVED = ("Arrived", "Joined")
MAP_PROCESS_ID = "arrival_and_deployment_lifecycle_v3"

before = doc.get_doc_before_save()
old = before.get("workflow_state") if before else None
state = doc.get("workflow_state")
ccp = doc.candidate_country_process
moved = state != old

# The one_fm controller sends the emails and the Second Onboarding Officer's ToDo until its removal is confirmed on
# the Process, so the script sends them only after that (nobody gets them twice).
process_name = frappe.db.get_value("BPMN Process Model", {"process_id": MAP_PROCESS_ID}, "process_name")
backend_removed = bool(process_name) and frappe.db.get_value(
    "Process", process_name, "backend_code_removal_status") == "Removed on Production"

# Candidate name for the emails: the Job Applicant's name, else the one on the arrival
display_name = doc.candidate_name
if ccp:
    ja = frappe.db.get_value(CCP, ccp, "job_applicant")
    if ja:
        display_name = frappe.db.get_value("Job Applicant", ja, "applicant_name") or doc.candidate_name

# Which old (non-map) assignments to finish, and how. While the one_fm controller is still there it does this itself
# (and has just given the Transportation Manager a new ToDo), so the script leaves the ToDos alone.
close_all = False
cancel_pickup = False
if state == "Onboarding Confirmed" and moved and ccp:
    close_all = True
if old == "Onboarding Confirmed" and ccp and (state in ARRIVED or state == "Did Not Arrive"):
    cancel_pickup = True
if (state == "Did Not Arrive" and moved) or (state in ARRIVED and old not in ARRIVED):
    close_all = True

if not backend_removed:
    close_all = False
    cancel_pickup = False
if cancel_pickup and doc.transportation_manager:
    for t in frappe.get_all("ToDo", filters={"reference_type": doc.doctype, "reference_name": doc.name,
                                             "status": "Open", "allocated_to": doc.transportation_manager},
                            fields=["name", "type"]):
        if t.type != "Process":
            frappe.db.set_value("ToDo", t.name, "status", "Cancelled")
if close_all:
    for t in frappe.get_all("ToDo", filters={"reference_type": doc.doctype, "reference_name": doc.name, "status": "Open"},
                            fields=["name", "type"]):
        if t.type != "Process":
            frappe.db.set_value("ToDo", t.name, "status", "Closed")
if close_all or cancel_pickup:
    still_open = frappe.get_all("ToDo", filters={"reference_type": doc.doctype, "reference_name": doc.name,
                                                 "status": "Open"}, pluck="allocated_to")
    frappe.db.set_value(doc.doctype, doc.name, "_assign", json.dumps(sorted(set(still_open))), update_modified=False)

# Sender of the emails: the outgoing mailbox under the Recruiter's name (else whoever is acting), replies to them
sender_user = doc.recruiter or frappe.session.user
sender_full_name = frappe.db.get_value("User", sender_user, "full_name")
sender_email = frappe.db.get_value("User", sender_user, "email")
outgoing = frappe.db.get_value("Email Account", {"default_outgoing": 1, "enable_outgoing": 1}, "email_id")
sender = None
if outgoing:
    sender = (sender_full_name.replace(",", " ") + " <" + outgoing + ">") if sender_full_name else outgoing
assigned_by = "<p>Arrival ticket was assigned by " + frappe.utils.escape_html(sender_full_name or sender_user) + ".</p>"

# 1. Submitted to onboarding: the Second Onboarding Officer's ToDo and one email to both officers
bulk_call = str(frappe.form_dict.get("cmd") or "").endswith("bulk_submit_to_onboarding")
if backend_removed and state == "Pending Onboarding" and moved and doc.onboarding_officer:
    second = doc.second_onboarding_officer
    if second and second != doc.onboarding_officer and not frappe.db.exists(
        "ToDo", {"reference_type": doc.doctype, "reference_name": doc.name, "status": "Open", "allocated_to": second}
    ):
        frappe.get_doc({
            "doctype": "ToDo",
            "allocated_to": second,
            "reference_type": doc.doctype,
            "reference_name": doc.name,
            "assigned_by": frappe.session.user,
            "description": "Dear Onboarding Officer,\n\nKindly prepare onboarding for " + str(display_name)
                           + ", arriving on " + str(doc.arrival_date or "TBD") + ".",
        }).insert()

    officer_emails = []
    for officer in (doc.onboarding_officer, doc.second_onboarding_officer):
        if officer:
            email = frappe.db.get_value("User", officer, "email")
            if email:
                officer_emails.append(email)

    if officer_emails and not bulk_call:
        # The candidate table, under its arrival date (e.g. 25th May 2023)
        if doc.arrival_date:
            d = frappe.utils.getdate(doc.arrival_date)
            if 11 <= d.day % 100 <= 13 or d.day % 10 not in (1, 2, 3):
                suffix = "th"
            elif d.day % 10 == 1:
                suffix = "st"
            elif d.day % 10 == 2:
                suffix = "nd"
            else:
                suffix = "rd"
            months = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                      "October", "November", "December"]
            heading = str(d.day) + suffix + " " + months[d.month - 1] + " " + str(d.year)
        else:
            heading = "TBD"
        cell = 'style="border:1px solid #ccc;padding:4px 8px"'
        headers = ["S.No", "Arrival and Deployment", "Job Applicant", "Hiring Type", "Agency", "Department",
                   "Designation", "Candidate Name", "Nationality", "Gender", "DOB", "Passport #"]
        values = [1, doc.job_applicant, doc.hiring_type or ("Overseas" if ccp else "Local"), doc.agency_name,
                  doc.department, doc.designation, doc.candidate_name, doc.nationality, doc.gender,
                  frappe.utils.formatdate(doc.date_of_birth) if doc.date_of_birth else "", doc.passport_number]
        # plain loops: a Server Script's list comprehension cannot see the script's own variables
        cells = []
        for v in values:
            cells.append("<td " + cell + ">" + frappe.utils.escape_html(str(v or "")) + "</td>")
        cells.insert(1, "<td " + cell + '><a href="/app/arrival-and-deployment/' + doc.name + '">'
                     + frappe.utils.escape_html(doc.name) + "</a></td>")
        # no "+=" either: a Server Script cannot run augmented assignment
        header_row = "<tr>"
        for h in headers:
            header_row = header_row + "<th " + cell + ">" + h + "</th>"
        header_row = header_row + "</tr>"
        table = ("<p><b>Arrival Date:</b> " + frappe.utils.escape_html(heading) + "</p>"
                 + '<table style="border-collapse:collapse">' + header_row + "<tr>" + "".join(cells) + "</tr></table>")

        cc = None
        if doc.email_onboarding_mailbox:
            cc = frappe.db.get_value("Arrival Department Email",
                                     {"parenttype": "Hiring Settings", "department": "Onboarding"}, "email")
        frappe.sendmail(
            recipients=officer_emails,
            cc=cc,
            sender=sender,
            reply_to=sender_email,
            subject="New Candidate Ready for Onboarding: " + frappe.utils.escape_html(str(display_name))
                    + ", arriving " + frappe.utils.formatdate(doc.arrival_date),
            message="<p>Dear Onboarding Team,</p><p>A new candidate is ready for onboarding:</p>" + table
                    + '<p>Please review the <a href="/app/arrival-and-deployment/' + doc.name
                    + '">Arrival and Deployment Document</a> and prepare accordingly.</p>' + assigned_by,
        )

# 2. Arrived or Did Not Arrive: tell the Recruiter
outcome = None
if state == "Did Not Arrive" and moved:
    outcome = "Did Not Arrive"
elif state in ARRIVED and old not in ARRIVED:
    outcome = "Joined"
if backend_removed and outcome and doc.recruiter:
    recruiter_email = frappe.db.get_value("User", doc.recruiter, "email")
    if recruiter_email:
        designation = None
        if ccp:
            ja = frappe.db.get_value(CCP, ccp, "job_applicant")
            if ja:
                row = frappe.db.get_value("Job Applicant", ja, ["designation", "one_fm_designation"], as_dict=True)
                if row:
                    designation = row.designation or row.one_fm_designation
        arrived = outcome == "Joined"
        name_html = frappe.utils.escape_html(doc.candidate_name or "")
        frappe.sendmail(
            recipients=[recruiter_email],
            subject=("Candidate Arrived" if arrived else "Urgent: Candidate Did Not Arrive") + " - " + name_html,
            message="<p>Dear Recruiter,</p><p>Please be informed that the candidate <b>" + name_html + "</b> ("
                    + (frappe.utils.escape_html(designation) if designation else "N/A") + ") "
                    + ("has arrived as scheduled." if arrived else "did not arrive as scheduled.")
                    + '</p><p>Please review the <a href="/app/arrival-and-deployment/' + doc.name
                    + '">Arrival and Deployment Document</a>' + ("" if arrived else " and take necessary action") + ".</p>",
        )

# 3. Candidate Country Process: department, status and plan
if ccp:
    if doc.department and not frappe.db.get_value(CCP, ccp, "department"):
        frappe.db.set_value(CCP, ccp, "department", doc.department)

    if state == "Pending Onboarding" and moved and frappe.db.get_value(CCP, ccp, "status") == "In Process":
        frappe.db.set_value(CCP, ccp, "status", "Arriving")
    elif state in ARRIVED and old not in ARRIVED:
        frappe.db.set_value(CCP, ccp, "status", "Joined")
    elif state == "Did Not Arrive" and moved:
        frappe.db.set_value(CCP, ccp, "status", "Did Not Arrive")

    # Save the CCP so it recalculates its live plan. Not on insert: the CCP that creates this arrival is still being
    # saved, and saving it again from inside would make a second Arrival and Deployment.
    if moved and before:
        try:
            frappe.get_doc(CCP, ccp).save()
        except Exception as e:
            frappe.log_error(title="CCP Recalculate Error",
                             message="Failed to recalculate CCP live ETA for " + str(ccp) + ": " + str(e))
''',
	"Arrival v3 - Before Delete": r'''# Site Server Script (not part of the map). Type DocType Event, reference doctype Arrival and Deployment, event Before Delete. Copied from BA (2026-11-18 12:29:10.149212).
# Replaces the Arrival and Deployment controller on_trash(): a wrong arrival is deleted, so free the Candidate Country
# Process tracker row (the step goes back to Pending) and put the CCP back In Process if this arrival had moved it to
# Arriving. Frappe removes the ToDos itself.
CCP = "Candidate Country Process"
DETAILS = "Candidate Country Process Details"
SUBMITTED = ("Pending Onboarding", "Onboarding Confirmed", "Pick Up Arranged", "Pending Support Departments")
ccp = doc.candidate_country_process

if ccp:
    if (
        doc.get("workflow_state") in SUBMITTED
        and frappe.db.get_value(CCP, ccp, "status") == "Arriving"
        and not frappe.db.exists("Arrival and Deployment", {
            "candidate_country_process": ccp,
            "name": ["!=", doc.name],
            "workflow_state": ["in", list(SUBMITTED)],
        })
    ):
        frappe.db.set_value(CCP, ccp, "status", "In Process")

    rows = frappe.get_all(DETAILS, filters={"parent": ccp, "reference_type": doc.doctype, "reference_name": doc.name},
                          pluck="name")
    for row in rows:
        frappe.db.set_value(DETAILS, row, {"reference_name": None, "status": "Pending", "actual_date": None},
                            update_modified=True)

    if rows:
        try:
            frappe.get_doc(CCP, ccp).save()
        except Exception as e:
            frappe.log_error(title="CCP Recalculate Error",
                             message="Failed to recalculate CCP live ETA for " + str(ccp) + ": " + str(e))
''',
}

TRANSPORTATION_USER = "test_ad_transport@example.com"
SECOND_TRANSPORTATION_USER = "test_ad_transport_2@example.com"
SIGNING_RECRUITER = "test_ad_signing_recruiter@example.com"


def run_script(script_name, doc):
	"""Run a Server Script body on the arrival the way the engine or the DocType Event does."""
	exec(SCRIPTS[script_name], {"frappe": frappe, "json": json, "doc": doc})


def run_after_save(doc, old_state):
	"""Run After Save as if the arrival had just moved from old_state (None: just inserted)."""
	before = None
	if old_state:
		before = frappe.get_doc(doc.as_dict())
		before.workflow_state = old_state
	doc._doc_before_save = before
	run_script("Arrival v3 - After Save", doc)


def backend_removed(removed):
	"""Answer After Save's lookup of the Process backend_code_removal_status."""
	real_get_value = frappe.db.get_value

	def get_value(doctype, *args, **kwargs):
		if doctype == "BPMN Process Model":
			return "Arrival and Deployment Lifecycle"
		if doctype == "Process" and "backend_code_removal_status" in args:
			return "Removed on Production" if removed else "Pending"
		return real_get_value(doctype, *args, **kwargs)

	return patch.object(frappe.db, "get_value", get_value)


def bulk_email_rules(rules=True):
	"""Stand in for site_rules("Arrival - Bulk Emails"): the script's functions, or None when it is missing."""
	namespace = None
	if rules:
		namespace = {"frappe": frappe}
		exec(SCRIPTS["Arrival - Bulk Emails"], namespace)
	return patch("one_fm.one_fm.processa_rules.site_rules", return_value=namespace)


def fake_process(next_state):
	"""Stand in for the Processa step: move the arrival, or send it back when it has no Arrival Date."""

	def complete(name, action):
		if not frappe.db.get_value("Arrival and Deployment", name, "arrival_date"):
			raise frappe.ValidationError("Please ensure Arrival Date is filled before submitting to Onboarding.")
		doc = frappe.get_doc("Arrival and Deployment", name)
		doc.workflow_state = next_state
		doc.save()

	return patch("one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment.complete_processa_task", complete)


def make_user(email, first_name, last_name=None):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": first_name, "last_name": last_name, "send_welcome_email": 0}
		).insert()


def _make_ccp(candidate_name):
	from one_fm.one_fm.doctype.candidate_country_process.test_candidate_country_process import (
		make_agency_country_process,
	)

	return frappe.get_doc(
		{
			"doctype": "Candidate Country Process",
			"candidate_name": candidate_name,
			"agency_country_process": make_agency_country_process(),
			"start_date": "2026-10-01",
		}
	).insert()


def _make_tracked_ccp(candidate_name, department=None):
	"""A Candidate Country Process with an "Arrival & Deployment" tracker row."""
	from one_fm.one_fm.doctype.candidate_country_process.test_candidate_country_process import (
		make_agency_country_process,
		make_ccp_doc,
	)

	return (
		make_ccp_doc([{"process_name": "Arrival & Deployment", "duration_in_days": 5, "status": "Pending"}])
		.update(
			{
				"agency_country_process": make_agency_country_process(),
				"candidate_name": candidate_name,
				"department": department,
			}
		)
		.insert()
	)


def _make_arrival(candidate_name, arrival_date="2026-10-20", transportation_manager=None, recruiter="Administrator"):
	return frappe.get_doc(
		{
			"doctype": "Arrival and Deployment",
			"candidate_name": candidate_name,
			"arrival_date": arrival_date,
			"recruiter": recruiter,
			"onboarding_officer": "Administrator",
			"transportation_manager": transportation_manager,
		}
	).insert()


def _make_overseas_arrival(ccp, department=None):
	make_user(SIGNING_RECRUITER, "Signing", "Recruiter")
	make_user(TRANSPORTATION_USER, "Transport")
	return frappe.get_doc(
		{
			"doctype": "Arrival and Deployment",
			"candidate_country_process": ccp.name,
			"arrival_date": "2026-10-20",
			"ticket_attachment": "/private/files/test_ticket.pdf",
			"recruiter": SIGNING_RECRUITER,
			"onboarding_officer": "Administrator",
			"transportation_manager": TRANSPORTATION_USER,
			"department": department,
		}
	).insert()


class TestArrivalMapScripts(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_user(SIGNING_RECRUITER, "Signing", "Recruiter")

	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)

	def test_set_recruiter_takes_the_owner_when_blank(self):
		ard = _make_arrival("Test Set Recruiter Owner", recruiter=None)
		frappe.db.set_value("Arrival and Deployment", ard.name, {"owner": SIGNING_RECRUITER, "recruiter": None})
		ard.reload()

		run_script("Arrival - Set Recruiter", ard)

		self.assertEqual(frappe.db.get_value("Arrival and Deployment", ard.name, "recruiter"), SIGNING_RECRUITER)

	def test_set_recruiter_leaves_an_administrator_owner_and_a_set_recruiter_alone(self):
		by_admin = _make_arrival("Test Set Recruiter Admin", recruiter=None)
		frappe.db.set_value("Arrival and Deployment", by_admin.name, "recruiter", None)
		by_admin.reload()
		run_script("Arrival - Set Recruiter", by_admin)
		self.assertIsNone(frappe.db.get_value("Arrival and Deployment", by_admin.name, "recruiter"))

		already_set = _make_arrival("Test Set Recruiter Kept")
		frappe.db.set_value("Arrival and Deployment", already_set.name, "owner", SIGNING_RECRUITER)
		already_set.reload()
		run_script("Arrival - Set Recruiter", already_set)
		self.assertEqual(frappe.db.get_value("Arrival and Deployment", already_set.name, "recruiter"), "Administrator")


class TestArrivalValidateScript(FrappeTestCase):
	def test_submit_needs_the_arrival_date_the_ticket_and_the_onboarding_officer(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.workflow_state = "Pending Onboarding"
		with self.assertRaisesRegex(frappe.ValidationError, "Arrival Date"):
			run_script("Arrival v3 - Validate", doc)

		doc.arrival_date = "2026-10-20"
		with self.assertRaisesRegex(frappe.ValidationError, "Onboarding Officer"):
			run_script("Arrival v3 - Validate", doc)

		doc.onboarding_officer = "Administrator"
		run_script("Arrival v3 - Validate", doc)

		doc.candidate_country_process = "CCP-TEST"
		with self.assertRaisesRegex(frappe.ValidationError, "Ticket"):
			run_script("Arrival v3 - Validate", doc)
		doc.ticket_attachment = "/private/files/test-ticket.pdf"
		run_script("Arrival v3 - Validate", doc)

	def test_overseas_confirm_needs_a_transportation_manager(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.workflow_state = "Onboarding Confirmed"
		run_script("Arrival v3 - Validate", doc)

		doc.candidate_country_process = "CCP-TEST"
		with self.assertRaisesRegex(frappe.ValidationError, "Transportation Manager"):
			run_script("Arrival v3 - Validate", doc)
		doc.transportation_manager = "Administrator"
		run_script("Arrival v3 - Validate", doc)

	def test_status_hiring_type_and_tracker_row_follow_the_state(self):
		ccp = _make_tracked_ccp("_Test Validate Tracker")
		doc = frappe.new_doc("Arrival and Deployment")
		run_script("Arrival v3 - Validate", doc)
		self.assertEqual(doc.hiring_type, "Local")

		doc.update(
			{
				"candidate_country_process": ccp.name,
				"arrival_date": "2026-10-20",
				"transportation_manager": "Administrator",
				"workflow_state": "Onboarding Confirmed",
			}
		)
		run_script("Arrival v3 - Validate", doc)
		row = ccp.agency_process_details[0]
		row.reload()
		self.assertEqual((doc.status, doc.hiring_type), ("Arriving", "Overseas"))
		self.assertEqual((row.status, str(row.actual_date)), ("Arriving", "2026-10-20"))

		doc.workflow_state = "Arrived"
		run_script("Arrival v3 - Validate", doc)
		row.reload()
		self.assertEqual((doc.status, row.status), ("Joined", "Joined"))

	def test_the_department_on_the_ccp_wins(self):
		ccp = _make_tracked_ccp("_Test Validate Department", department="_Test Arrival Department A")
		doc = frappe.new_doc("Arrival and Deployment")
		doc.candidate_country_process = ccp.name
		doc.department = "_Test Arrival Department B"

		run_script("Arrival v3 - Validate", doc)

		self.assertEqual(doc.department, "_Test Arrival Department A")


class TestArrivalAfterSaveScript(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_user(SIGNING_RECRUITER, "Signing", "Recruiter")
		make_user(TRANSPORTATION_USER, "Transport")

	def submitted(self, arrival):
		arrival.workflow_state = "Pending Onboarding"
		with backend_removed(False):
			run_after_save(arrival, "Draft")

	def test_submit_moves_an_in_process_ccp_to_arriving_and_leaves_a_closed_one_alone(self):
		ccp = _make_ccp("Test Arriving On Submit")
		self.submitted(_make_overseas_arrival(ccp))
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "Arriving")

		closed = _make_ccp("Test Closed CCP On Submit")
		arrival = _make_overseas_arrival(closed)
		frappe.db.set_value("Candidate Country Process", closed.name, "status", "on Hold")
		self.submitted(arrival)
		self.assertEqual(frappe.db.get_value("Candidate Country Process", closed.name, "status"), "on Hold")

	def test_the_outcome_sets_the_ccp_status(self):
		for outcome, status in (("Arrived", "Joined"), ("Did Not Arrive", "Did Not Arrive")):
			ccp = _make_ccp(f"Test CCP {outcome}")
			arrival = _make_overseas_arrival(ccp)
			arrival.workflow_state = outcome
			with backend_removed(False):
				run_after_save(arrival, "Pick Up Arranged")
			self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), status)

	def test_department_entered_on_the_arrival_fills_a_blank_ccp(self):
		ccp = _make_ccp("Test Arrival Department Fills CCP")
		arrival = _make_overseas_arrival(ccp, department="_Test Arrival Department B")
		with backend_removed(False):
			run_after_save(arrival, None)

		self.assertEqual(
			frappe.db.get_value("Candidate Country Process", ccp.name, "department"), "_Test Arrival Department B"
		)

	def test_emails_go_out_only_after_the_backend_code_is_removed(self):
		arrival = _make_arrival("Test After Save Emails", recruiter=SIGNING_RECRUITER)
		arrival.workflow_state = "Pending Onboarding"
		with backend_removed(False), patch("frappe.sendmail") as sendmail:
			run_after_save(arrival, "Draft")
		sendmail.assert_not_called()

		with backend_removed(True), patch("frappe.sendmail") as sendmail:
			run_after_save(arrival, "Draft")
		self.assertEqual(
			sendmail.call_args.kwargs["recipients"], [frappe.db.get_value("User", "Administrator", "email")]
		)
		self.assertIn("Arrival ticket was assigned by Signing Recruiter.", sendmail.call_args.kwargs["message"])

		arrival.workflow_state = "Arrived"
		with backend_removed(True), patch("frappe.sendmail") as sendmail:
			run_after_save(arrival, "Onboarding Confirmed")
		self.assertEqual(sendmail.call_args.kwargs["recipients"], [SIGNING_RECRUITER])
		self.assertTrue(sendmail.call_args.kwargs["subject"].startswith("Candidate Arrived"))


class TestArrivalBeforeDeleteScript(FrappeTestCase):
	def submit_arrival(self, ccp, candidate_name, workflow_state="Pending Onboarding"):
		ard = _make_arrival(candidate_name)
		frappe.db.set_value(
			"Arrival and Deployment",
			ard.name,
			{"candidate_country_process": ccp.name, "workflow_state": workflow_state},
		)
		return ard.name

	def delete(self, name):
		run_script("Arrival v3 - Before Delete", frappe.get_doc("Arrival and Deployment", name))
		frappe.delete_doc("Arrival and Deployment", name)

	def test_deleting_an_overseas_arrival_frees_the_tracker_row(self):
		ccp = _make_tracked_ccp("_Test Delete Arrival Frees Row")
		arrival = self.submit_arrival(ccp, "Test Delete Frees CCP Row")
		row = ccp.agency_process_details[0]
		row.db_set(
			{
				"reference_type": "Arrival and Deployment",
				"reference_name": arrival,
				"status": "Arriving",
				"actual_date": "2026-10-20",
			}
		)
		frappe.db.set_value("Candidate Country Process", ccp.name, "status", "Arriving")

		self.delete(arrival)

		row.reload()
		self.assertEqual((row.reference_name, row.status, row.actual_date), (None, "Pending", None))
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "In Process")

	def test_ccp_stays_arriving_while_another_submitted_arrival_holds_it(self):
		ccp = _make_tracked_ccp("_Test Delete Arrival Sibling")
		first = self.submit_arrival(ccp, "Test Delete First Of Two")
		second = self.submit_arrival(ccp, "Test Delete Second Of Two", workflow_state="Onboarding Confirmed")
		draft = self.submit_arrival(ccp, "Test Delete Draft", workflow_state="Draft")
		frappe.db.set_value("Candidate Country Process", ccp.name, "status", "Arriving")

		self.delete(draft)
		self.delete(first)
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "Arriving")

		self.delete(second)
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "In Process")


class TestPendingOnboardingEditors(FrappeTestCase):
	def test_onboarding_officer_and_recruiter_can_edit_pending_onboarding(self):
		from one_fm.patches.v15_0 import (
			allow_onboarding_officer_to_edit_pending_onboarding_arrivals as patch_module,
		)

		if not frappe.db.exists("Workflow", "Arrival and Deployment"):
			self.skipTest("Arrival and Deployment workflow is created by earlier patches")
		workflow = frappe.get_doc("Workflow", "Arrival and Deployment")
		workflow.states = [
			d
			for d in workflow.states
			if not (d.state == "Pending Onboarding" and d.allow_edit == "Onboarding Officer")
		]
		recruiter_row = next(d for d in workflow.states if d.state == "Pending Onboarding")
		recruiter_row.message = "Test Pending Onboarding message"
		workflow.save()

		patch_module.execute()
		patch_module.execute()

		workflow = frappe.get_doc("Workflow", "Arrival and Deployment")
		rows = {d.allow_edit: d for d in workflow.states if d.state == "Pending Onboarding"}
		self.assertCountEqual(rows, ["Recruiter", "Onboarding Officer"])
		self.assertEqual(rows["Onboarding Officer"].message, "Test Pending Onboarding message")
		self.assertEqual(rows["Onboarding Officer"].doc_status, rows["Recruiter"].doc_status)


class TestArrivalEndsWithTransportation(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from one_fm.patches.v15_0 import end_arrival_at_transportation_confirmation

		if not frappe.db.exists("Workflow", "Arrival and Deployment"):
			raise unittest.SkipTest("Arrival and Deployment workflow is created by earlier patches")
		end_arrival_at_transportation_confirmation.execute()

	def test_workflow_offers_confirm_onboarding_then_arrival_by_hire_type(self):
		workflow = frappe.get_doc("Workflow", "Arrival and Deployment")
		transitions = {(t.state, t.action, t.allowed): t.condition or "" for t in workflow.transitions}

		self.assertIn(("Pending Onboarding", "Confirm Onboarding", "Onboarding Officer"), transitions)
		self.assertIn(("Pending Onboarding", "Confirm Onboarding", "Recruiter"), transitions)
		self.assertIn(("Pick Up Arranged", "Arrived", "Recruiter"), transitions)
		self.assertEqual(transitions[("Onboarding Confirmed", "Arrived", "Recruiter")], "")
		self.assertNotIn(("Onboarding Confirmed", "Arrange Pick Up", "Recruiter"), transitions)
		self.assertNotIn(("Onboarding Confirmed", "Did Not Arrive", "Transportation Manager"), transitions)
		self.assertNotIn(("Onboarding Confirmed", "Arrived", "Transportation Manager"), transitions)
		self.assertEqual(
			transitions[("Onboarding Confirmed", "Arrange Pick Up", "Transportation Manager")],
			"doc.candidate_country_process",
		)
		self.assertIn(("Pick Up Arranged", "Arrived", "Transportation Manager"), transitions)
		self.assertIn(("Pick Up Arranged", "Did Not Arrive", "Transportation Manager"), transitions)
		self.assertEqual(
			transitions[("Onboarding Confirmed", "Did Not Arrive", "Onboarding Officer")],
			"not doc.candidate_country_process",
		)
		editors = {(d.state, d.allow_edit) for d in workflow.states}
		self.assertIn(("Onboarding Confirmed", "Transportation Manager"), editors)
		self.assertFalse([t for t in workflow.transitions if t.action == "Submit to Support Departments"])
		self.assertFalse(frappe.db.exists("DocType", "Arrival Acknowledgement"))

	def test_the_patch_turns_the_workflow_off_and_starts_new_arrivals_in_draft(self):
		from one_fm.patches.v15_0.move_arrival_and_deployment_to_processa import execute

		frappe.db.set_value("Workflow", "Arrival and Deployment", "is_active", 1)
		execute()
		execute()

		self.assertEqual(frappe.db.get_value("Workflow", "Arrival and Deployment", "is_active"), 0)
		meta = frappe.get_meta("Arrival and Deployment", cached=False)
		self.assertEqual(meta.get_field("workflow_state").default, "Draft")

	def test_mandatory_fields_stay_mandatory_after_draft(self):
		meta = frappe.get_meta("Arrival and Deployment")
		for fieldname in ("onboarding_officer", "arrival_date"):
			self.assertEqual(
				meta.get_field(fieldname).mandatory_depends_on,
				'eval:doc.workflow_state && doc.workflow_state != "Draft"',
			)


class TestCandidateDetails(FrappeTestCase):
	def test_candidate_detail_fields_fetch_from_existing_fields(self):
		meta = frappe.get_meta("Arrival and Deployment")
		for fieldname in (
			"job_applicant",
			"department",
			"agency",
			"agency_name",
			"gender",
			"nationality",
			"date_of_birth",
		):
			link_field, source = meta.get_field(fieldname).fetch_from.split(".")
			linked_doctype = meta.get_field(link_field).options
			self.assertTrue(
				frappe.get_meta(linked_doctype).has_field(source),
				f"{fieldname} fetches {linked_doctype}.{source}, which does not exist",
			)

	def test_designation_falls_back_to_one_fm_designation(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			get_job_applicant_designation,
		)

		with patch.object(
			frappe.db,
			"get_value",
			return_value=frappe._dict(designation=None, one_fm_designation="Security Guard"),
		):
			self.assertEqual(get_job_applicant_designation("HR-APP-TEST"), "Security Guard")
		with patch.object(
			frappe.db,
			"get_value",
			return_value=frappe._dict(designation="Janitor", one_fm_designation="Security Guard"),
		):
			self.assertEqual(get_job_applicant_designation("HR-APP-TEST"), "Janitor")
		self.assertIsNone(get_job_applicant_designation(None))

	def test_department_comes_from_the_candidate_country_process(self):
		self.assertEqual(
			frappe.get_meta("Arrival and Deployment").get_field("department").fetch_from,
			"candidate_country_process.department",
		)

	def test_a_typed_department_saves_on_the_ccp_and_reaches_the_arrival(self):
		ccp = _make_tracked_ccp("Test Typed Department", department="Security Guards - Avenues Mall")
		arrival = _make_overseas_arrival(ccp)

		self.assertFalse(frappe.db.exists("Department", "Security Guards - Avenues Mall"))
		self.assertEqual(arrival.department, "Security Guards - Avenues Mall")

	def test_backfill_sets_hiring_type_department_and_agency(self):
		from one_fm.patches.v15_0 import set_hiring_type_and_agency_on_arrivals

		ccp = _make_ccp("Test Backfill CCP")
		agency = frappe.db.get_value(
			"Agency", frappe.db.get_value("Agency Country Process", ccp.agency_country_process, "agency"), ["name", "agency"], as_dict=True
		)
		frappe.db.set_value(
			"Candidate Country Process",
			ccp.name,
			{"agency": agency.name, "agency_name": agency.agency, "department": "_Test Backfill Department"},
		)
		local = _make_arrival("Test Backfill Local")
		overseas = _make_arrival("Test Backfill Overseas")
		frappe.db.set_value("Arrival and Deployment", overseas.name, "candidate_country_process", ccp.name)
		frappe.db.set_value(
			"Arrival and Deployment", {"name": ["in", [local.name, overseas.name]]}, "hiring_type", None, update_modified=False
		)

		set_hiring_type_and_agency_on_arrivals.execute()

		self.assertEqual(frappe.db.get_value("Arrival and Deployment", local.name, "hiring_type"), "Local")
		row = frappe.db.get_value(
			"Arrival and Deployment",
			overseas.name,
			["hiring_type", "department", "agency", "agency_name"],
			as_dict=True,
		)
		self.assertEqual(row.hiring_type, "Overseas")
		self.assertEqual(row.department, "_Test Backfill Department")
		self.assertEqual(row.agency, agency.name)
		self.assertEqual(row.agency_name, agency.agency)

	def test_backfill_skips_a_ccp_whose_job_applicant_no_longer_exists(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			get_job_applicant_designation,
		)
		from one_fm.patches.v15_0 import set_candidate_details_on_arrivals

		ccp = frappe.get_all("Candidate Country Process", pluck="name", limit=1)
		if not ccp:
			raise unittest.SkipTest("No Candidate Country Process to point at a missing Job Applicant")
		frappe.db.set_value("Candidate Country Process", ccp[0], "job_applicant", "HR-APP-DOES-NOT-EXIST")
		ard = frappe.get_doc(
			{
				"doctype": "Arrival and Deployment",
				"candidate_name": "Test Missing Job Applicant",
				"arrival_date": "2026-10-20",
			}
		).insert()
		frappe.db.set_value("Arrival and Deployment", ard.name, "candidate_country_process", ccp[0])

		set_candidate_details_on_arrivals.execute()

		self.assertIsNone(frappe.db.get_value("Arrival and Deployment", ard.name, "job_applicant"))
		self.assertIsNone(get_job_applicant_designation("HR-APP-DOES-NOT-EXIST"))

	def test_backfill_skips_an_arrival_whose_ccp_no_longer_exists(self):
		from one_fm.patches.v15_0 import set_candidate_details_on_arrivals

		ard = frappe.get_doc(
			{
				"doctype": "Arrival and Deployment",
				"candidate_name": "Test Missing CCP",
				"arrival_date": "2026-10-20",
			}
		).insert()
		frappe.db.set_value(
			"Arrival and Deployment", ard.name, "candidate_country_process", "CCP-DOES-NOT-EXIST"
		)

		set_candidate_details_on_arrivals.execute()

		self.assertIsNone(frappe.db.get_value("Arrival and Deployment", ard.name, "job_applicant"))

	def test_patch_moves_in_process_ccps_with_a_submitted_arrival_to_arriving(self):
		from one_fm.patches.v15_0 import set_ccp_arriving_for_submitted_arrivals

		submitted = _make_ccp("Test Patch Submitted")
		draft = _make_ccp("Test Patch Draft")
		arrival = _make_overseas_arrival(submitted)
		frappe.db.set_value("Arrival and Deployment", arrival.name, "workflow_state", "Pending Onboarding")
		frappe.db.set_value("Candidate Country Process", submitted.name, "status", "In Process")
		_make_overseas_arrival(draft)

		set_ccp_arriving_for_submitted_arrivals.execute()

		self.assertEqual(frappe.db.get_value("Candidate Country Process", submitted.name, "status"), "Arriving")
		self.assertEqual(frappe.db.get_value("Candidate Country Process", draft.name, "status"), "In Process")


class TestBulkArrivals(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for user in (TRANSPORTATION_USER, SECOND_TRANSPORTATION_USER):
			make_user(user, "Transport")
		make_user(SIGNING_RECRUITER, "Signing", "Recruiter")

	def setUp(self):
		# Only the grouped bulk emails are under test here. After Save's own emails (sent once the backend
		# is "Removed on Production", and skipped on a real bulk request) are in TestArrivalAfterSaveScript.
		single_emails_off = backend_removed(False)
		single_emails_off.start()
		self.addCleanup(single_emails_off.stop)

	def test_bulk_submit_sends_one_email_and_reports_what_could_not_move(self):
		first = _make_arrival("Test Bulk One")
		second = _make_arrival("Test Bulk Two")
		no_date = _make_arrival("Test Bulk No Date")
		frappe.db.set_value("Arrival and Deployment", no_date.name, "arrival_date", None)

		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_submit_to_onboarding,
		)

		with fake_process("Pending Onboarding"), bulk_email_rules(), patch("frappe.sendmail") as sendmail, patch(
			"frappe.msgprint"
		) as msgprint:
			bulk_submit_to_onboarding(frappe.as_json([first.name, second.name, no_date.name]))

		self.assertEqual(sendmail.call_count, 1)
		message = sendmail.call_args.kwargs["message"]
		self.assertIn("Arrival ticket was assigned by Administrator.", message)
		self.assertEqual(
			sendmail.call_args.kwargs["reply_to"], frappe.db.get_value("User", "Administrator", "email")
		)
		self.assertIn("Test Bulk One", message)
		self.assertIn("Arrival and Deployment Documents</a> and prepare accordingly.", message)
		self.assertIn(first.name, message.split("/app/arrival-and-deployment?name=")[1].split('"')[0].replace("%2D", "-"))
		self.assertIn("Test Bulk Two", message)
		self.assertNotIn("Test Bulk No Date", message)
		self.assertIn(no_date.name, msgprint.call_args.args[0])
		self.assertEqual(
			frappe.db.get_value("Arrival and Deployment", first.name, "workflow_state"), "Pending Onboarding"
		)
		self.assertEqual(
			frappe.db.get_value("Arrival and Deployment", no_date.name, "workflow_state"), "Draft"
		)

	def test_bulk_confirm_sends_each_transportation_manager_their_own_email(self):
		arrivals = [
			_make_arrival("Test Pickup One", transportation_manager=TRANSPORTATION_USER),
			_make_arrival("Test Pickup Two", transportation_manager=TRANSPORTATION_USER),
			_make_arrival("Test Pickup Three", transportation_manager=SECOND_TRANSPORTATION_USER),
		]
		for arrival in arrivals:
			arrival.workflow_state = "Pending Onboarding"
			arrival.save()

		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_confirm_onboarding,
		)

		with fake_process("Onboarding Confirmed"), bulk_email_rules(), patch("frappe.sendmail") as sendmail:
			bulk_confirm_onboarding(frappe.as_json([a.name for a in arrivals]))

		recipients = sorted(tuple(c.kwargs["recipients"]) for c in sendmail.call_args_list)
		self.assertEqual(recipients, [(TRANSPORTATION_USER,), (SECOND_TRANSPORTATION_USER,)])

	def test_bulk_submit_signs_the_email_as_the_submitter(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_submit_to_onboarding,
		)

		mine = _make_arrival("Test Signed Mine")
		theirs = _make_arrival("Test Signed Theirs", recruiter=SIGNING_RECRUITER)

		with fake_process("Pending Onboarding"), bulk_email_rules(), patch("frappe.sendmail") as sendmail:
			bulk_submit_to_onboarding(frappe.as_json([mine.name, theirs.name]))

		self.assertEqual(
			[c.kwargs["reply_to"] for c in sendmail.call_args_list],
			[frappe.db.get_value("User", "Administrator", "email")],
		)

	def test_pickup_email_names_the_recruiter_who_assigned_the_ticket(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_confirm_onboarding,
		)

		arrival = _make_arrival(
			"Test Signed Pickup", transportation_manager=TRANSPORTATION_USER, recruiter=SIGNING_RECRUITER
		)
		arrival.workflow_state = "Pending Onboarding"
		arrival.save()

		with fake_process("Onboarding Confirmed"), bulk_email_rules(), patch("frappe.sendmail") as sendmail:
			bulk_confirm_onboarding(frappe.as_json([arrival.name]))

		self.assertEqual(sendmail.call_args.kwargs["reply_to"], SIGNING_RECRUITER)
		self.assertIn("Arrival ticket was assigned by Signing Recruiter.", sendmail.call_args.kwargs["message"])

	def test_a_missing_bulk_emails_script_is_reported_and_nothing_moves(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_confirm_onboarding,
			bulk_submit_to_onboarding,
		)

		arrival = _make_arrival("Test Bulk Emails Missing")
		for bulk_action in (bulk_submit_to_onboarding, bulk_confirm_onboarding):
			with fake_process("Pending Onboarding"), bulk_email_rules(rules=False), patch("frappe.sendmail"):
				with self.assertRaisesRegex(frappe.ValidationError, "Arrival - Bulk Emails is missing"):
					bulk_action(frappe.as_json([arrival.name]))
		self.assertEqual(frappe.db.get_value("Arrival and Deployment", arrival.name, "workflow_state"), "Draft")

	def test_an_arrival_with_no_running_process_is_reported(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import complete_processa_task

		ard = _make_arrival("Test No Process")
		frappe.db.delete("BPMN Process Instance", {"context_doctype": "Arrival and Deployment", "context_docname": ard.name})
		with self.assertRaises(frappe.ValidationError):
			complete_processa_task(ard.name, "Submit to Onboarding")

	def test_email_has_one_table_per_arrival_date(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			build_arrivals_tables,
		)

		tables = build_arrivals_tables(
			[
				_make_arrival("Test Flight A1", arrival_date="2026-10-20"),
				_make_arrival("Test Flight A2", arrival_date="2026-10-20"),
				_make_arrival("Test Flight B1", arrival_date="2026-10-22"),
			]
		)
		self.assertEqual(tables.count("<table"), 2)
		self.assertIn("<b>Arrival Date:</b> 20th October 2026", tables)
		self.assertIn("<b>Arrival Date:</b> 22nd October 2026", tables)
		first = frappe.get_value("Arrival and Deployment", {"candidate_name": "Test Flight A1"}, "name")
		self.assertIn(f'<a href="/app/arrival-and-deployment/{first}">{first}</a>', tables)

	def test_arrival_date_reads_as_an_ordinal_date(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			format_arrival_date,
		)

		self.assertEqual(format_arrival_date("2023-05-25"), "25th May 2023")
		self.assertEqual(format_arrival_date("2023-05-01"), "1st May 2023")
		self.assertEqual(format_arrival_date("2023-05-02"), "2nd May 2023")
		self.assertEqual(format_arrival_date("2023-05-03"), "3rd May 2023")
		self.assertEqual(format_arrival_date("2023-05-11"), "11th May 2023")
		self.assertEqual(format_arrival_date("2023-05-22"), "22nd May 2023")
		self.assertEqual(format_arrival_date(None), "TBD")

	def test_one_ticket_is_attached_to_every_selected_arrival_still_open(self):
		ticket = frappe.get_doc(
			{"doctype": "File", "file_name": "test-ticket.txt", "content": b"ticket", "is_private": 1}
		).insert()
		draft = _make_arrival("Test Ticket Draft")
		pending = _make_arrival("Test Ticket Pending")
		pending.workflow_state = "Pending Onboarding"
		pending.save()
		arrived = _make_arrival("Test Ticket Arrived")
		for state in ("Pending Onboarding", "Onboarding Confirmed", "Arrived"):
			arrived.workflow_state = state
			arrived.save()

		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_attach_ticket,
		)

		bulk_attach_ticket(frappe.as_json([draft.name, pending.name, arrived.name]), ticket.file_url)

		for arrival in (draft, pending):
			self.assertEqual(
				frappe.db.get_value("Arrival and Deployment", arrival.name, "ticket_attachment"),
				ticket.file_url,
			)
			self.assertTrue(
				frappe.db.exists("File", {"file_url": ticket.file_url, "attached_to_name": arrival.name})
			)
		self.assertIsNone(frappe.db.get_value("Arrival and Deployment", arrived.name, "ticket_attachment"))


class TestJobApplicantConnection(FrappeTestCase):
	def test_connections_count_the_linked_job_applicant(self):
		from one_fm.utils import get_sibling_counts

		job_applicant = frappe.get_all("Job Applicant", pluck="name", limit=1)
		if not job_applicant:
			raise unittest.SkipTest("No Job Applicant to link on this site")
		ard = _make_arrival("Test Job Applicant Connection")
		frappe.db.set_value("Arrival and Deployment", ard.name, "job_applicant", job_applicant[0])

		counts = get_sibling_counts("Arrival and Deployment", ard.name, frappe.as_json(["Job Applicant"]))

		self.assertEqual(
			counts["count"]["external_links_found"],
			[{"doctype": "Job Applicant", "count": 1, "open_count": 0}],
		)


class TestBulkEditArrivalDate(FrappeTestCase):
	def test_list_edit_is_on_and_sets_one_arrival_date_on_every_selected_arrival(self):
		from frappe.desk.doctype.bulk_update.bulk_update import submit_cancel_or_update_docs

		from one_fm.patches.v15_0 import allow_bulk_edit_on_ccp_and_arrival_list_views

		allow_bulk_edit_on_ccp_and_arrival_list_views.execute()
		arrivals = [_make_arrival(f"Test Bulk Edit Date {i}") for i in range(3)]

		# Bulk update commits after every record, which would keep the test data on the site.
		with patch.object(frappe.db, "commit"):
			failed = submit_cancel_or_update_docs(
				"Arrival and Deployment",
				[arrival.name for arrival in arrivals],
				action="update",
				data={"arrival_date": "2026-11-05"},
			)

		self.assertEqual(failed, [])
		self.assertEqual(frappe.db.get_value("List View Settings", "Arrival and Deployment", "allow_edit"), 1)
		self.assertEqual(frappe.db.get_value("List View Settings", "Candidate Country Process", "allow_edit"), 1)
		for arrival in arrivals:
			self.assertEqual(str(frappe.db.get_value("Arrival and Deployment", arrival.name, "arrival_date")), "2026-11-05")


class TestArrivalPermissions(FrappeTestCase):
	def test_recruiter_cannot_delete_a_finished_arrival(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import has_permission

		ard = frappe.new_doc("Arrival and Deployment")
		with patch("frappe.get_roles", return_value=["Recruiter"]):
			for state in ("Pending Onboarding", "Onboarding Confirmed", "Pick Up Arranged"):
				ard.workflow_state = state
				self.assertIsNone(has_permission(ard, "delete", user=TRANSPORTATION_USER))
			for state in ("Arrived", "Joined", "Did Not Arrive"):
				ard.workflow_state = state
				self.assertFalse(has_permission(ard, "delete", user=TRANSPORTATION_USER))
				self.assertIsNone(has_permission(ard, "write", user=TRANSPORTATION_USER))

		with patch("frappe.get_roles", return_value=["Recruiter", "Recruitment Manager"]):
			self.assertIsNone(has_permission(ard, "delete", user=TRANSPORTATION_USER))

	def test_patch_only_adds_delete_to_existing_custom_docperm_rows(self):
		from one_fm.patches.v15_0 import allow_recruiter_to_delete_arrivals

		frappe.db.delete("Custom DocPerm", {"parent": "Arrival and Deployment", "role": "Senior Recruiter"})
		for role in ("Recruiter", "HR User"):
			if not frappe.db.exists("Custom DocPerm", {"parent": "Arrival and Deployment", "role": role, "permlevel": 0}):
				frappe.get_doc(
					{
						"doctype": "Custom DocPerm",
						"parent": "Arrival and Deployment",
						"parenttype": "DocType",
						"parentfield": "permissions",
						"role": role,
						"permlevel": 0,
						"read": 1,
						"write": 1,
					}
				).insert()

		allow_recruiter_to_delete_arrivals.execute()
		allow_recruiter_to_delete_arrivals.execute()

		perm = {"parent": "Arrival and Deployment", "permlevel": 0}
		self.assertEqual(frappe.db.get_value("Custom DocPerm", {**perm, "role": "Recruiter"}, "delete"), 1)
		self.assertFalse(frappe.db.get_value("Custom DocPerm", {**perm, "role": "HR User"}, "delete"))
		self.assertFalse(frappe.db.exists("Custom DocPerm", {"parent": "Arrival and Deployment", "role": "Senior Recruiter"}))
