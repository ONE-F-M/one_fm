"""Tests for the move of the Leave Application lifecycle into Processa.

They need no Leave Application data: the Processa calls are mocked, so run them
with --skip-before-tests and never against a shared database.
"""
import importlib
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides import leave_application as leave_override
from one_fm.overrides.leave_application import LeaveApplicationOverride
from one_fm.one_fm import hr_utils


MOVED_METHODS = (
	"custom_notify_employee", "notify_employee", "enqueue_notification_method", "is_app_user",
	"notify_leave_approver", "send_leave_details_email_to_employee", "send_proposed_date_email",
	"approve_attendance_check", "clear_employee_schedules", "close_todo", "close_shifts",
	"unlink_attendance_check", "close_leave_acknowledgement_if_below_threshold",
)


# The Server Script bodies the two maps run, mirrored so they are reviewed with the code
# they replaced. TestSiteMatchesMirror fails if a site record drifts from these.
SCRIPT_BODIES = {
	"Apply Approved Leave Updates": '''# Runs right after Set Approved (submit). The leave ledger entries are posted by on_submit (HRMS).
# Every step is safe to rerun on Retry.
from frappe.model.workflow import apply_workflow

doc.reload()
from_date, to_date = frappe.utils.getdate(doc.from_date), frappe.utils.getdate(doc.to_date)
today = frappe.utils.getdate()

# Employee goes on Vacation when the leave is running today and its type is flagged for it.
if from_date <= today <= to_date:
	vacation_types = set(frappe.get_all("Leave Type", {"custom_update_employee_status_to_vacation": 1}, pluck="name"))
	if doc.leave_type in vacation_types:
		frappe.db.set_value("Employee", doc.employee, "status", "Vacation")

# Draft Attendance Checks in the period are marked On Leave and approved.
try:
	for name in frappe.get_all("Attendance Check", {"docstatus": 0, "employee": doc.employee, "date": ["between", (from_date, to_date)]}, pluck="name"):
		frappe.db.set_value("Attendance Check", name, "attendance_status", "On Leave")
		apply_workflow(frappe.get_doc("Attendance Check", name), "Approve")
except Exception:
	frappe.log_error(title="Error Updating Attendance Check", message=frappe.get_traceback())
	frappe.throw(frappe._("An Error Occured while updating Attendance Checks. Please review the error logs"))

# The employee's schedules for the leave period are removed.
frappe.db.delete("Employee Schedule", {"employee": doc.employee, "date": ["between", (from_date, to_date)]})

# Open ToDos on the application are closed, except the GS accommodation checkout task.
for name in frappe.get_all("ToDo", {"reference_type": "Leave Application", "reference_name": doc.name, "assignment_rule": ["not in", ["Leave Application - Approved"]], "status": "Open"}, pluck="name"):
	frappe.db.set_value("ToDo", name, "status", "Closed")

# Submitted Shift Assignments starting in the period are deleted and unlinked from Attendance Checks.
try:
	for shift in frappe.get_all("Shift Assignment", {"employee": doc.employee, "start_date": ["between", (from_date, to_date)], "docstatus": 1}, pluck="name"):
		check = frappe.db.exists("Attendance Check", {"shift_assignment": shift})
		if check:
			frappe.db.set_value("Attendance Check", check, {"shift_assignment": "", "has_shift_assignment": 0})
		frappe.db.delete("Shift Assignment", {"name": shift, "docstatus": 1})
	frappe.msgprint(msg=f"Shift Assignments for {doc.employee_name} between {doc.from_date} and {doc.to_date} have been deleted", alert=1)
except Exception:
	frappe.log_error(message=frappe.get_traceback(), title="Error Closing Shifts")

# Attendance is marked On Leave / Holiday for the period (same method as the Update Attendance button).
doc.update_attendance()

# Annual Leave that takes the balance to the threshold deactivates the employee's Leave Acknowledgement Forms.
if doc.leave_type == "Annual Leave":
	threshold = frappe.db.get_single_value("HR Settings", "annual_leave_threshold") or 60
	if (doc.leave_balance or 0) - doc.total_leave_days <= threshold:
		for name in frappe.get_all("Leave Acknowledgement Form", {"employee": doc.employee, "is_active": 1}, pluck="name"):
			frappe.db.set_value("Leave Acknowledgement Form", name, "is_active", 0, update_modified=False)

# Hajj leave marks the employee as having gone to Hajj.
if doc.status == "Approved" and frappe.db.get_value("Leave Type", doc.leave_type, "one_fm_is_hajj_leave") == 1:
	frappe.db.set_value("Employee", doc.employee, "went_to_hajj", True)
''',
	"Apply Proposed Dates": '''# Accept Proposed Dates: copy the proposed period onto the application and save it. Gate: never throws.
doc.reload()
doc.from_date = doc.custom_propose_from_date
doc.to_date = doc.custom_propose_to_date
doc.total_leave_days = doc.custom_total_propose_leave_days
try:
	doc.save()
	result["dates_saved"] = True
	result["message"] = ""
except Exception as e:
	frappe.clear_last_message()
	result["dates_saved"] = False
	result["message"] = frappe._("The proposed dates could not be applied: {0}").format(frappe.utils.strip_html(str(e)))
''',
	"Apply Rejected Leave Updates": '''# Past days of a rejected leave become Absent (was on_update, status Rejected).
today = frappe.utils.getdate()
day = frappe.utils.getdate(doc.from_date)
end = frappe.utils.getdate(doc.to_date)
while day <= end:
	if day < today:
		names = frappe.get_all("Attendance", filters={"employee": doc.employee, "attendance_date": day}, pluck="name")
		if frappe.db.exists("Attendance", {"employee": doc.employee, "attendance_date": day, "docstatus": 1}):
			for name in names:
				frappe.db.set_value("Attendance", name, {"status": "Absent", "comment": "Leave Appication {0} Rejected".format(doc.name)})
		else:
			frappe.get_doc({
				"doctype": "Attendance",
				"employee": doc.employee,
				"attendance_date": day,
				"roster_type": "Basic",
				"status": "Absent",
			}).submit()
	day = frappe.utils.add_days(day, 1)

# Tell the employee in the mobile app that the leave was rejected.
from one_fm.api.notification import create_mobile_notification_log
create_mobile_notification_log("Leave Application Rejected | تم رفض طلب الإجازة", "Leave application {0} was rejected.".format(doc.name), frappe.db.get_value("Employee", doc.employee, "user_id"), doc)
''',
	"Assign Accommodation Checkout": '''# Replaces the "Leave Application - Approved" Assignment Rule: ToDo for the GS employee of the
# Annual Leave "Assigning GS Employee" Process Task while the employee is still checked in.
rule = "Leave Application - Approved"
task = frappe.db.get_value("Process Task", {"task": "Assigning GS Employee", "process_name": "Annual Leave"}, "name")
user = task and frappe.db.get_value("Process Task", task, "employee_user")
already = frappe.db.exists("ToDo", {"reference_type": "Leave Application", "reference_name": doc.name, "allocated_to": user, "status": "Open"})
if user and not already:
	frappe.get_doc({
		"doctype": "ToDo",
		"allocated_to": user,
		"reference_type": "Leave Application",
		"reference_name": doc.name,
		"assignment_rule": rule,
		"description": frappe.render_template(frappe.db.get_value("Assignment Rule", rule, "description") or "", doc.as_dict()),
		"priority": "Medium",
		"date": frappe.utils.today(),
	}).insert()
''',
	"Check Proposed Dates": '''# Gate: Propose New Dates needs the proposed dates the form's Propose New Dates dialog saves. Never throws.
doc.reload()
ok = bool(doc.custom_propose_from_date and doc.custom_propose_to_date)
result["dates_proposed"] = ok
result["message"] = "" if ok else frappe._("Use the Propose New Dates button to enter the proposed dates, then choose Propose New Dates again.")
''',
	"Close Leave Accommodation Checkout ToDo": '''# The employee has checked out: mark the Leave Application and close the GS checkout ToDo
# that "Assign Accommodation Checkout" opened (was on_submit reapply_leave_application_assignment_rules).
if doc.type == "OUT" and doc.leave_application:
	leave = doc.leave_application
	frappe.db.set_value("Leave Application", leave, "custom_accommodation_checked_out", 1)
	for name in frappe.get_all("ToDo", filters={
		"reference_type": "Leave Application",
		"reference_name": leave,
		"assignment_rule": "Leave Application - Approved",
		"status": "Open",
	}, pluck="name"):
		frappe.db.set_value("ToDo", name, "status", "Cancelled")
	# db.set_value skips ToDo.on_update, so refresh the assignee list shown on the leave.
	open_users = frappe.get_all("ToDo", filters={
		"reference_type": "Leave Application",
		"reference_name": leave,
		"status": "Open",
	}, pluck="allocated_to")
	frappe.db.set_value("Leave Application", leave, "_assign", frappe.as_json(sorted(set(open_users))), update_modified=False)
	result["gs_todo_closed"] = True
''',
	"Notify Employee Of Leave Status": '''# Pending email/push on creation, approval email/push after submit (HR Settings send_leave_notification).
from one_fm.processor import sendemail
from one_fm.api.api import push_notification_rest_api_for_leave_application

doc.reload()
send = doc.status != "Approved" or frappe.db.get_single_value("HR Settings", "send_leave_notification")
template = frappe.db.get_single_value("HR Settings", "leave_status_notification_template")
if send and not template:
	frappe.msgprint(frappe._("Please set default template for Leave Status Notification in HR Settings."))
elif send:
	try:
		employee = frappe.db.get_value("Employee", doc.employee, ["employee_name_in_arabic", "user_id", "employee_id", "personal_email", "employee_name"], as_dict=True) or frappe._dict()
		approver = frappe.db.get_value("Employee", {"company_email": doc.leave_approver}, ["employee_name_in_arabic", "employee_name"], as_dict=True) or frappe._dict()
		leave_type_in_arabic = frappe.db.get_value("Leave Type", doc.leave_type, "custom_leave_type_name_in_arabic")
		args = doc.as_dict()
		args["employee_name_in_arabic"] = employee.get("employee_name_in_arabic")
		args["leave_approver_in_arabic"] = approver.get("employee_name_in_arabic")
		args["leave_approver_in_english"] = approver.get("employee_name")
		args["status"] = "Pending" if args.get("status") == "Open" else "Approved"
		translated = frappe.get_all("Translation", filters={"source_text": args["status"]}, fields=["translated_text"], limit=1)
		args["status_in_arabic"] = translated[0].translated_text if translated else args["status"]
		args["leave_type_in_arabic"] = leave_type_in_arabic or doc.leave_type
		args["doc_url"] = frappe.utils.get_url_to_form("Leave Application", doc.name)
		email_template = frappe.get_doc("Email Template", "Leave Employee Approval Notification" if args["status"] == "Approved" else template)
		message = frappe.render_template(email_template.response_html, args)
		user_id = employee.get("user_id") or ""
		is_app_user = bool(user_id and employee.get("employee_id") and user_id.split("@")[0].lower() == employee.employee_id.lower())
		if is_app_user:
			push_notification_rest_api_for_leave_application(doc.employee, email_template.subject, message, doc.name)
			frappe.msgprint(frappe._("Push notification sent to {0} via mobile application").format(doc.employee), alert=True)
		elif user_id:
			sendemail(
				recipients=[user_id, employee.get("personal_email") or ""],
				subject="ا  طلب الإجازة تمت الموافقة عليه – تأكيد  Leave Application Approved – Confirmation",
				message=message, reference_doctype=doc.doctype, reference_name=doc.name, attachments=[],
			)
			frappe.msgprint(frappe._("Email Sent to Employee {0}").format(employee.get("employee_name")))
	except Exception:
		frappe.log_error(message=frappe.get_traceback(), title="Leave Notification")
''',
	"Notify Employee Of Proposed Dates": '''# Email the employee the dates the approver proposed.
from one_fm.processor import sendemail

doc.reload()
info = frappe.db.get_value("Employee", doc.employee, ["employee_name_in_arabic", "employee_id", "personal_email", "company_email", "prefered_email"], as_dict=1) or frappe._dict()
args = frappe._dict({
	"employee_name_in_arabic": info.get("employee_name_in_arabic"), "employee_name": doc.employee_name,
	"employee_id": info.get("employee_id"), "leave_type": doc.leave_type, "from_date": doc.from_date, "to_date": doc.to_date,
	"total_leave_days": doc.total_leave_days, "suggested_start_date": doc.custom_propose_from_date,
	"suggested_end_date": doc.custom_propose_to_date, "total_suggected_days": doc.custom_total_propose_leave_days,
	"workflow_state": doc.workflow_state, "posting_date": doc.posting_date, "base_url": frappe.utils.get_url(),
	"doc_type": doc.doctype, "doc_name": doc.name,
})
recipients = list({v for v in (info.get("personal_email"), info.get("company_email"), info.get("prefered_email")) if v is not None})
sendemail(sender=frappe.db.get_value("Email Account", {"default_outgoing": 1}, "email_id") or None, recipients=recipients,
	message=frappe.render_template("one_fm/templates/emails/leave_proposal_status.html", args),
	subject="طلب الإجازة – اقتراح تعديل تواريخ الإجازة|Leave Application – Suggested Adjustment to Leave Dates",
	delayed=False, is_scheduler_email=False, is_external_mail=True)

# Tell the employee in the mobile app that new dates were proposed.
from one_fm.api.notification import create_mobile_notification_log
create_mobile_notification_log("New dates proposed for your leave | تم اقتراح تواريخ جديدة لإجازتك", "Leave application {0}: the approver proposed {1} to {2}.".format(doc.name, doc.custom_propose_from_date, doc.custom_propose_to_date), frappe.db.get_value("Employee", doc.employee, "user_id"), doc)
''',
	"Notify Leave Approver": '''# Entering Pending Approver: details email to the employee, approval request to the leave approver.
from one_fm.processor import sendemail

doc.reload()
sender = frappe.db.get_value("Email Account", {"default_outgoing": 1}, "email_id") or None
info = frappe.db.get_value("Employee", doc.employee, ["employee_name_in_arabic", "employee_id", "personal_email", "company_email", "prefered_email"], as_dict=1) or frappe._dict()
line_manager_ar = frappe.db.get_value("Employee", {"user_id": doc.leave_approver}, "employee_name_in_arabic")

header_eng = "Leave Application Details – Confirmation"
header_arabic = "تفاصيل طلب الإجازة - تأكيد"
details = frappe._dict({
	"doc_name": doc.name, "doc_type": doc.doctype, "header_eng": header_eng, "header_arabic": header_arabic,
	"employee_name_eng": doc.employee_name, "employee_name_arabic": info.get("employee_name_in_arabic") or "",
	"employee_id": doc.employee, "leave_type_eng": doc.leave_type, "from_date": doc.from_date, "to_date": doc.to_date,
	"total_leave_days": doc.total_leave_days, "date_of_application": doc.posting_date,
	"leave_approver": doc.leave_approver_name, "leave_approver_in_arabic": line_manager_ar,
	"status": doc.workflow_state, "doc_link": frappe.utils.get_url_to_form("Leave Application", doc.name),
})
recipients = list(set(filter(None, [info.get("personal_email"), info.get("company_email"), info.get("prefered_email")])))
sendemail(sender=sender, recipients=recipients,
	message=frappe.render_template("one_fm/templates/emails/leave_application_details_for_employee.html", details),
	subject=f"{header_arabic} | {header_eng}", delayed=False, is_scheduler_email=False, is_external_mail=True)

try:
	template = frappe.db.get_single_value("HR Settings", "leave_approval_notification_template")
	if not template:
		frappe.msgprint(frappe._("Please set default template for Leave Approval Notification in HR Settings."))
	else:
		args = frappe._dict({
			"employee_name_in_arabic": info.get("employee_name_in_arabic"), "employee_name": doc.employee_name,
			"line_manager": doc.leave_approver_name, "line_manager_in_arabic": line_manager_ar,
			"employee_id": info.get("employee_id"), "leave_type": doc.leave_type, "from_date": doc.from_date,
			"to_date": doc.to_date, "total_leave_days": doc.total_leave_days, "workflow_state": doc.workflow_state,
			"posting_date": doc.posting_date, "base_url": frappe.utils.get_url(), "doc_type": doc.doctype, "doc_name": doc.name,
			"show_workflow_buttons": 0, "workflow_buttons_html": "",
		})
		email_template = frappe.get_doc("Email Template", template)
		if email_template.get("add_workflow_action_buttons_to_email"):
			from one_fm.utils import get_workflow_action_buttons_html
			args["show_workflow_buttons"] = 1
			args["workflow_buttons_html"] = get_workflow_action_buttons_html(doc, doc.leave_approver or "")
		subject = f"طلب الإجازة تم تقديمه للموافقة – {info.get('employee_name_in_arabic')} | Leave Application Submitted for Approval  – {doc.employee_name}"
		sendemail(sender=sender, recipients=[doc.leave_approver], message=frappe.render_template(email_template.response_html, args),
			subject=subject, delayed=False, is_scheduler_email=False, is_external_mail=True)
except Exception:
	frappe.log_error(message=frappe.get_traceback(), title="Leave Notification")
''',
	"Read Civil ID Assurance Level": '''# Routes approval: Low/Medium -> Pending HR, High -> Pending Confirmation, anything else -> Approved.
result["assurance_level"] = frappe.db.get_value("Employee", doc.employee, "custom_civil_id_assurance_level") or ""
''',
}


class TestLeaveApplicationProcessaScripts(FrappeTestCase):
	def test_moved_methods_are_gone_from_override(self):
		for name in MOVED_METHODS:
			self.assertFalse(
				name in LeaveApplicationOverride.__dict__,
				"{0} should now be a Processa Server Script task".format(name),
			)
		self.assertFalse(hasattr(leave_override, "ReassignDutiesToReliever"))
		self.assertFalse(hasattr(leave_override, "ReassignDocumentToLeaveApplicant"))

	def test_kept_methods_remain(self):
		for name in ("update_attendance", "after_insert", "on_update", "on_submit"):
			self.assertIn(name, LeaveApplicationOverride.__dict__)

	def test_utils_functions_removed(self):
		utils = importlib.import_module("one_fm.utils")
		self.assertFalse(hasattr(utils, "leave_appillication_on_submit"))
		self.assertFalse(hasattr(utils, "update_employee_hajj_status"))

	def test_hooks_no_longer_reference_removed_code(self):
		hooks = frappe.get_hooks("doc_events").get("Leave Application", {})
		self.assertNotIn("on_submit", hooks)
		cron = frappe.get_hooks("scheduler_events").get("cron", {})
		cron_methods = [method for methods in cron.values() for method in methods]
		self.assertFalse([m for m in cron_methods if m.endswith("notify_for_open_leave_application")])
		self.assertTrue([m for m in cron_methods if m.endswith("notify_for_employee_docs_expiry")])

	def test_reset_status_on_amend_sets_rejected(self):
		doc = frappe._dict(amended_from=None, status="Open", workflow_state="Rejected", custom_reason_for_cancel="")
		LeaveApplicationOverride.reset_status_on_amend(doc)
		self.assertEqual(doc.status, "Rejected")

	def test_close_leaves_completes_forward_tasks_until_approved(self):
		states = iter(["Open", "Pending Approver", "Approved", "Approved", "Approved"])
		completed = []

		def fake_complete(leave):
			completed.append(leave)
			return "Approve"

		seen_flag = []

		def fake_get_value(doctype, name, field):
			seen_flag.append(frappe.flags.get("approve_leave_without_attachment"))
			return next(states)

		with patch.object(leave_override, "complete_forward_task", side_effect=fake_complete), \
			patch("frappe.db.get_value", side_effect=fake_get_value), \
			patch("frappe.db.commit"), patch("frappe.db.rollback"):
			leave_override.close_leaves(["LEAVE-1"])

		self.assertEqual(len(completed), 2)
		# the flag is set while the loop runs and cleared again afterwards
		self.assertTrue(all(seen_flag))
		self.assertFalse(frappe.flags.get("approve_leave_without_attachment"))

	def test_close_leaves_reports_leave_with_no_waiting_task(self):
		with patch.object(leave_override, "complete_forward_task", return_value=None), \
			patch("frappe.db.get_value", return_value="Open"), \
			patch("frappe.db.commit"), patch("frappe.db.rollback"), \
			patch("frappe.new_doc") as new_doc:
			leave_override.close_leaves(["LEAVE-1"], user="Administrator")
		self.assertIn("not approved", new_doc.return_value.email_content)

	def test_fix_sick_leave_enqueues_above_five(self):
		names = frappe.as_json(["L{0}".format(i) for i in range(6)])
		with patch("frappe.enqueue") as enqueue, patch.object(leave_override, "close_leaves") as close:
			leave_override.fix_sick_leave(names)
		enqueue.assert_called_once()
		close.assert_not_called()

	def test_fix_sick_leave_runs_inline_up_to_five(self):
		names = frappe.as_json(["L{0}".format(i) for i in range(5)])
		with patch("frappe.enqueue") as enqueue, patch.object(leave_override, "close_leaves") as close:
			leave_override.fix_sick_leave(names)
		close.assert_called_once()
		enqueue.assert_not_called()

	def test_proof_document_check_skipped_when_flag_set(self):
		doc = frappe._dict(leave_type="Annual Leave", proof_documents=[])
		frappe.flags.approve_leave_without_attachment = True
		try:
			# returns early, before raising for a missing proof document
			self.assertIsNone(hr_utils.validate_leave_proof_document_requirement(doc, "validate"))
		finally:
			frappe.flags.approve_leave_without_attachment = False

	def test_patch_disables_rules_and_workflow(self):
		patch_module = importlib.import_module(
			"one_fm.patches.v15_0.disable_leave_application_workflow_and_assignment_rules"
		)
		self.assertEqual(len(patch_module.LEAVE_APPLICATION_ASSIGNMENT_RULES), 6)


def run_script(name, doc):
	"""Run a mirrored body the way the engine does: plain exec with frappe, doc and result."""
	result = {}
	exec(SCRIPT_BODIES[name], {"frappe": frappe, "doc": doc, "result": result})
	return result


class FakeDoc(frappe._dict):
	def reload(self):
		pass


class TestSiteMatchesMirror(FrappeTestCase):
	def test_site_scripts_match_mirror(self):
		for name, body in SCRIPT_BODIES.items():
			site_body = frappe.db.get_value("Server Script", name, "script")
			if site_body is None:
				continue
			self.assertEqual(site_body.strip(), body.strip(), "Server Script {0} drifted from the mirror".format(name))


class TestLeaveScriptBehaviour(FrappeTestCase):
	def test_check_proposed_dates_gate(self):
		doc = FakeDoc(custom_propose_from_date="2026-12-01", custom_propose_to_date="2026-12-05")
		self.assertTrue(run_script("Check Proposed Dates", doc)["dates_proposed"])
		doc = FakeDoc(custom_propose_from_date="2026-12-01", custom_propose_to_date=None)
		result = run_script("Check Proposed Dates", doc)
		self.assertFalse(result["dates_proposed"])
		self.assertTrue(result["message"])

	def test_rejected_leave_marks_past_days_absent(self):
		today = frappe.utils.getdate()
		doc = FakeDoc(name="LA-1", employee="EMP-1", from_date=frappe.utils.add_days(today, -2), to_date=today)
		day_with_attendance = frappe.utils.add_days(today, -2)

		with patch("frappe.get_all", return_value=["ATT-1"]), \
			patch("frappe.db.exists", side_effect=lambda dt, f: f["attendance_date"] == day_with_attendance), \
			patch("frappe.db.set_value") as set_value, patch("frappe.get_doc") as get_doc, \
			patch("one_fm.api.notification.create_mobile_notification_log"):
			run_script("Apply Rejected Leave Updates", doc)

		set_value.assert_called_once_with("Attendance", "ATT-1", {"status": "Absent", "comment": "Leave Appication LA-1 Rejected"})
		# the other past day gets a new Absent attendance; today is left alone
		get_doc.assert_called_once()
		self.assertEqual(get_doc.call_args[0][0]["attendance_date"], frappe.utils.add_days(today, -1))
		self.assertEqual(get_doc.call_args[0][0]["status"], "Absent")
		get_doc.return_value.submit.assert_called_once()

	def test_rejected_leave_notifies_employee(self):
		today = frappe.utils.getdate()
		# future dates: no Attendance is created, only the mobile notification
		doc = FakeDoc(name="LA-1", employee="EMP-1", from_date=frappe.utils.add_days(today, 1), to_date=frappe.utils.add_days(today, 2))

		def fake_get_value(doctype, name, field=None, *args, **kwargs):
			return "emp@test" if (doctype == "Employee" and field == "user_id") else None

		with patch("frappe.db.get_value", side_effect=fake_get_value), \
			patch("frappe.get_doc") as get_doc, \
			patch("one_fm.api.notification.create_mobile_notification_log") as notify:
			run_script("Apply Rejected Leave Updates", doc)

		get_doc.assert_not_called()
		notify.assert_called_once()
		self.assertEqual(notify.call_args[0][2], "emp@test")
		self.assertIs(notify.call_args[0][3], doc)

	def test_proposed_dates_notifies_employee(self):
		doc = FakeDoc(
			name="LA-1", employee="EMP-1", employee_name="Emp", leave_type="Annual Leave",
			from_date="2026-12-01", to_date="2026-12-05", total_leave_days=5,
			custom_propose_from_date="2026-12-08", custom_propose_to_date="2026-12-12",
			custom_total_propose_leave_days=5, workflow_state="New Dates Proposed", posting_date="2026-11-20", doctype="Leave Application",
		)

		def fake_get_value(doctype, name, field=None, *args, **kwargs):
			return "emp@test" if (doctype == "Employee" and field == "user_id") else None

		with patch("frappe.db.get_value", side_effect=fake_get_value), \
			patch("one_fm.processor.sendemail") as sendemail, patch("frappe.render_template"), \
			patch("one_fm.api.notification.create_mobile_notification_log") as notify:
			run_script("Notify Employee Of Proposed Dates", doc)

		sendemail.assert_called_once()
		notify.assert_called_once()
		self.assertEqual(notify.call_args[0][2], "emp@test")
		self.assertIs(notify.call_args[0][3], doc)

	def test_approved_leave_updates(self):
		today = frappe.utils.getdate()
		doc = FakeDoc(
			name="LA-1", employee="EMP-1", employee_name="Emp", leave_type="Hajj Leave", status="Approved",
			from_date=frappe.utils.add_days(today, 1), to_date=frappe.utils.add_days(today, 3),
			leave_balance=0, total_leave_days=3,
		)
		doc.update_attendance = lambda: None

		def fake_get_all(doctype, *args, **kwargs):
			return ["TD-1"] if doctype == "ToDo" else []

		with patch("frappe.get_all", side_effect=fake_get_all), \
			patch("frappe.db.delete") as delete, patch("frappe.db.set_value") as set_value, \
			patch("frappe.db.get_value", return_value=1), patch("frappe.msgprint"):
			run_script("Apply Approved Leave Updates", doc)

		delete.assert_any_call("Employee Schedule", {"employee": "EMP-1", "date": ["between", (doc.from_date, doc.to_date)]})
		set_value.assert_any_call("ToDo", "TD-1", "status", "Closed")
		set_value.assert_any_call("Employee", "EMP-1", "went_to_hajj", True)

	def test_assign_accommodation_checkout_opens_gs_todo(self):
		doc = FakeDoc(name="LA-1")
		doc.as_dict = lambda: {}

		def fake_get_value(doctype, filters, field):
			return {"Process Task": "PT-1" if field == "name" else "gs@example.com", "Assignment Rule": ""}[doctype]

		with patch("frappe.db.get_value", side_effect=fake_get_value), \
			patch("frappe.db.exists", return_value=None), patch("frappe.get_doc") as get_doc:
			run_script("Assign Accommodation Checkout", doc)

		todo = get_doc.call_args[0][0]
		self.assertEqual(todo["allocated_to"], "gs@example.com")
		self.assertEqual(todo["assignment_rule"], "Leave Application - Approved")
		get_doc.return_value.insert.assert_called_once()

	def test_close_checkout_todo_on_out_movement(self):
		doc = FakeDoc(type="OUT", leave_application="LA-1")

		def fake_get_all(doctype, filters, pluck):
			return ["TD-1"] if filters.get("assignment_rule") else []

		with patch("frappe.get_all", side_effect=fake_get_all), patch("frappe.db.set_value") as set_value:
			result = run_script("Close Leave Accommodation Checkout ToDo", doc)

		set_value.assert_any_call("Leave Application", "LA-1", "custom_accommodation_checked_out", 1)
		set_value.assert_any_call("ToDo", "TD-1", "status", "Cancelled")
		self.assertTrue(result["gs_todo_closed"])


class TestAccommodationCancelReopensTodo(FrappeTestCase):
	def test_cancel_reopens_gs_todo_with_rule_name(self):
		alm = frappe.get_doc({"doctype": "Accommodation Leave Movement", "type": "OUT", "leave_application": "LA-1"})
		alm.name = "ALM-1"
		with patch("frappe.db.set_value") as set_value, \
			patch("frappe.db.get_value", return_value="gs@example.com"), \
			patch("frappe.desk.form.assign_to.add") as add:
			alm.reapply_leave_application_assignment_rules()

		set_value.assert_called_once_with("Leave Application", "LA-1", "custom_accommodation_checked_out", 0)
		args, kwargs = add.call_args
		self.assertEqual(args[0]["assign_to"], ["gs@example.com"])
		self.assertEqual(args[0]["assignment_rule"], "Leave Application - Approved")
		self.assertTrue(kwargs["ignore_permissions"])


class TestMobileV1LeaveApproverAction(FrappeTestCase):
	def _call(self, status, leave_approver=None, task=None):
		from one_fm.api.v1 import leave_application as v1

		doc = FakeDoc(name="LA-1", leave_approver=leave_approver or frappe.session.user)
		with patch("frappe.db.exists", return_value=True), patch("frappe.get_doc", return_value=doc), \
			patch("frappe.get_roles", return_value=["Leave Approver"]), \
			patch.object(v1, "get_waiting_leave_task", return_value=task) as get_task, \
			patch.object(v1, "complete_leave_task") as complete, \
			patch.object(v1, "response", side_effect=lambda message, code, *a, **k: code):
			code = v1.leave_approver_action("LA-1", status)
		return code, get_task, complete

	def test_approve_completes_approver_task(self):
		code, get_task, complete = self._call("Approved", task={"instance_name": "I", "task_id": "T"})
		self.assertEqual(code, 201)
		get_task.assert_called_once_with("LA-1", "Approve", workflow_state="Pending Approver")
		complete.assert_called_once_with({"instance_name": "I", "task_id": "T"}, "Approve")

	def test_reject_completes_approver_task(self):
		code, _get_task, complete = self._call("Rejected", task={"instance_name": "I", "task_id": "T"})
		self.assertEqual(code, 201)
		complete.assert_called_once_with({"instance_name": "I", "task_id": "T"}, "Reject")

	def test_no_waiting_task_returns_409(self):
		code, _get_task, complete = self._call("Approved", task=None)
		self.assertEqual(code, 409)
		complete.assert_not_called()

	def test_not_the_approver_returns_401(self):
		code, get_task, _complete = self._call("Approved", leave_approver="someone.else@example.com")
		self.assertEqual(code, 401)
		get_task.assert_not_called()
