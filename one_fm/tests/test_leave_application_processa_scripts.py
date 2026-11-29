# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Leave Cancellation Lifecycle process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today


SCRIPTS = {
	"Validate Leave Cancellation": """# Gate before Set Cancelled. Never throws: sets cancel_allowed and a message, and hands the
# fix-up task back to whoever pressed Cancel.
doc.reload()
requester = task_data.get("triggered_by") or task_data.get("assigned_user") or frappe.session.user
reason = doc.custom_reason_for_cancel or ""
message = ""
if doc.docstatus != 1:
	message = frappe._("Only a submitted Leave Application can be cancelled.")
elif not reason.strip() or len(reason) <= 10:
	message = frappe._("Please fill Reason for Cancelling (more than 10 characters) and save the form before resubmitting.")
elif doc.custom_is_paid and "System Manager" not in frappe.get_roles(requester):
	message = frappe._("This leave application has been paid and cannot be canceled. Please contact the Administrator.")
elif frappe.db.exists("Accommodation Leave Movement", {"leave_application": doc.name, "docstatus": ["!=", 2]}):
	message = frappe._("Cannot cancel Leave Application. There are submitted Accommodation Leave Movement records linked to this leave. Please cancel the movement records first.")

result["cancel_allowed"] = not message
result["message"] = message
result["assigned_user"] = requester
result["assigned_role"] = ""
""",
	"Apply Leave Cancellation Updates": """# Runs right after Set Cancelled. HRMS on_cancel reverses the leave ledger entries.
# Every step before the email is safe to rerun on Retry.
from one_fm.processor import sendemail

doc.reload()
today = frappe.utils.getdate()
from_date, to_date = frappe.utils.getdate(doc.from_date), frappe.utils.getdate(doc.to_date)
emp = frappe.get_doc("Employee", doc.employee)

# A running Annual Leave puts the employee back to Active (full save, as before).
if doc.status == "Cancelled" and doc.leave_type == "Annual Leave" and from_date <= today <= to_date and emp.status != "Active":
	emp.status = "Active"
	emp.save()

# Responsibilities handed to the reliever go back to the employee.
if doc.custom_reliever_ and frappe.db.exists("Reliever Assignment", {"name": doc.name}):
	frappe.enqueue("one_fm.one_fm.doctype.reliever_assignment.reliever_assignment.reassign_responsibilities", leave_application=doc.name)

# Annual Leave reliever schedules raise Roster Employee Actions.
if frappe.db.exists("Employee Schedule", {"leave_application": doc.name, "is_annual_leave_reliever": 1}):
	frappe.enqueue(
		"one_fm.one_fm.doctype.roster_employee_actions.roster_employee_actions.create_annual_leave_reliever_actions",
		leave_application=doc.name,
		enqueue_after_commit=True,
	)

# A leave that had started puts the employee back to Active; Hajj leave clears went_to_hajj.
if from_date < today:
	frappe.db.set_value("Employee", doc.employee, "status", "Active")
if doc.leave_type and frappe.db.get_value("Leave Type", doc.leave_type, "one_fm_is_hajj_leave") == 1:
	frappe.db.set_value("Employee", doc.employee, "went_to_hajj", False)

# On Leave / Half Day Attendance in the period is cancelled (HRMS cancel_attendance).
doc.cancel_attendance()

# Gmail out-of-office and the calendar event are removed.
frappe.enqueue("one_fm.utils.disable_out_of_office", employee_email=emp.user_id, queue="short", timeout=1200, is_async=True)
frappe.enqueue("one_fm.utils.cancel_calendar_event", employee_email=emp.user_id, leave_application_name=doc.name, queue="short", timeout=1200, is_async=True)

# Cancellation email to the leave approver, last so a Retry after any earlier failure sends it once.
employee_ar = frappe.db.get_value("Employee", doc.employee, "employee_name_in_arabic") or ""
approver = frappe.db.get_value("Employee", {"user_id": doc.leave_approver}, ["employee_name_in_arabic", "prefered_email"], as_dict=1) or frappe._dict()
header_eng = f"Leave Cancellation Notification – {doc.employee_name}"
header_arabic = f"إشعار إلغاء الإجازة - {employee_ar}"
args = frappe._dict({
	"doc_name": doc.name, "doc_type": doc.doctype, "header_eng": header_eng, "header_arabic": header_arabic,
	"approver_name_eng": doc.leave_approver_name, "approver_name_arabic": approver.get("employee_name_in_arabic") or "",
	"employee_name_eng": doc.employee_name, "employee_name_arabic": employee_ar, "employee_id": doc.employee,
	"leave_type_eng": doc.leave_type, "from_date": doc.from_date, "to_date": doc.to_date,
	"total_leave_days": doc.total_leave_days, "date_of_application": doc.posting_date,
	"date_of_cancellation": frappe.utils.get_date_str(frappe.utils.getdate(doc.modified)),
	"reason_of_cancellation": doc.custom_reason_for_cancel,
	"doc_link": frappe.utils.get_url_to_form("Leave Application", doc.name),
})
sendemail(sender=frappe.db.get_value("Email Account", {"default_outgoing": 1}, "email_id") or None,
	recipients=list(set(filter(None, [approver.get("prefered_email")]))),
	message=frappe.render_template("one_fm/templates/emails/leave_cancellation_email.html", args),
	subject=f"{header_arabic} | {header_eng}", delayed=False, is_scheduler_email=False, is_external_mail=True)

result["cancellation_approved"] = True
""",
}

VALIDATE = "Validate Leave Cancellation"
APPLY = "Apply Leave Cancellation Updates"
REASON_OK = "12345678901"  # 11 characters


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": "Leave Application",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	exec(SCRIPTS[script_name], namespace)
	return result


def leave(**kw):
	values = {
		"doctype": "Leave Application",
		"name": "HR-LAP-PROCESSA-TEST-1",
		"docstatus": 1,
		"status": "Cancelled",
		"custom_is_paid": 0,
		"custom_reason_for_cancel": REASON_OK,
	}
	values.update(kw)
	doc = frappe._dict(values)
	doc.reload = MagicMock()
	doc.cancel_attendance = MagicMock()
	return doc


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestValidateLeaveCancellation(FrappeTestCase):
	def validate(self, doc, roles=("Employee",), movement=False, **task_data):
		with patch("frappe.db.exists", return_value=movement), patch("frappe.get_roles", return_value=list(roles)):
			return run(VALIDATE, doc, **task_data)

	def test_ten_character_reason_is_refused(self):
		self.assertFalse(self.validate(leave(custom_reason_for_cancel="1234567890"))["cancel_allowed"])

	def test_eleven_character_reason_is_accepted(self):
		result = self.validate(leave(custom_reason_for_cancel=REASON_OK))
		self.assertTrue(result["cancel_allowed"])
		self.assertEqual(result["message"], "")

	def test_empty_or_blank_reason_is_refused(self):
		for reason in (None, "", "            "):
			self.assertFalse(self.validate(leave(custom_reason_for_cancel=reason))["cancel_allowed"], repr(reason))

	def test_unsubmitted_leave_is_refused(self):
		self.assertFalse(self.validate(leave(docstatus=0))["cancel_allowed"])

	def test_paid_leave_is_refused_for_a_non_system_manager(self):
		result = self.validate(leave(custom_is_paid=1), roles=("Employee", "HR Manager"))
		self.assertFalse(result["cancel_allowed"])
		self.assertTrue(result["message"])

	def test_paid_leave_is_accepted_for_a_system_manager(self):
		self.assertTrue(self.validate(leave(custom_is_paid=1), roles=("System Manager",))["cancel_allowed"])

	def test_roles_and_fix_task_are_those_of_the_requester(self):
		with patch("frappe.db.exists", return_value=False), patch("frappe.get_roles", return_value=["System Manager"]) as get_roles:
			result = run(VALIDATE, leave(custom_is_paid=1), triggered_by="boss@example.com")
		get_roles.assert_called_once_with("boss@example.com")
		self.assertEqual(result["assigned_user"], "boss@example.com")
		self.assertEqual(result["assigned_role"], "")

	def test_linked_open_accommodation_leave_movement_is_refused(self):
		doc = leave()
		with patch("frappe.db.exists", return_value="ALM-1") as exists:
			self.assertFalse(run(VALIDATE, doc)["cancel_allowed"])
		exists.assert_called_once_with("Accommodation Leave Movement", {"leave_application": doc.name, "docstatus": ["!=", 2]})

	def test_the_gate_reads_the_saved_form(self):
		doc = leave()
		self.validate(doc)
		doc.reload.assert_called_once()


class TestApplyLeaveCancellationUpdates(FrappeTestCase):
	def apply(self, doc, employee_status="On Leave", hajj=0, runs=1):
		employee = MagicMock(status=employee_status, user_id="emp@example.com")

		def get_value(doctype, filters=None, fieldname=None, *args, **kwargs):
			if doctype == "Leave Type":
				return hajj
			if doctype == "Employee" and isinstance(filters, dict):
				return frappe._dict(employee_name_in_arabic="", prefered_email="approver@example.com")
			return None

		with patch("frappe.get_doc", return_value=employee), patch("frappe.db.exists", return_value=False), \
				patch("frappe.db.get_value", side_effect=get_value), patch("frappe.db.set_value") as set_value, \
				patch("frappe.render_template", return_value=""), patch("frappe.enqueue") as enqueue, \
				patch("one_fm.processor.sendemail") as sendemail:
			for _ in range(runs):
				result = run(APPLY, doc)
		return result, employee, set_value, enqueue, sendemail

	def cancelled_leave(self, from_date, to_date, **kw):
		return leave(
			employee="EMP-1", employee_name="A B", leave_type="Annual Leave",
			from_date=from_date, to_date=to_date, modified="2099-01-01 10:00:00",
			leave_approver="approver@example.com", custom_reliever_=None, **kw,
		)

	def test_future_leave_cancels_attendance_mails_approver_and_clears_calendar(self):
		doc = self.cancelled_leave(add_days(today(), 5), add_days(today(), 8))
		result, employee, set_value, enqueue, sendemail = self.apply(doc)

		self.assertTrue(result["cancellation_approved"])
		doc.cancel_attendance.assert_called_once()
		employee.save.assert_not_called()
		set_value.assert_not_called()
		sendemail.assert_called_once()
		self.assertEqual(sendemail.call_args.kwargs["recipients"], ["approver@example.com"])
		methods = [c.args[0] for c in enqueue.call_args_list]
		self.assertEqual(methods, ["one_fm.utils.disable_out_of_office", "one_fm.utils.cancel_calendar_event"])

	def test_running_annual_leave_puts_the_employee_back_to_active(self):
		doc = self.cancelled_leave(add_days(today(), -2), add_days(today(), 2))
		_result, employee, set_value, _enqueue, _sendemail = self.apply(doc)

		self.assertEqual(employee.status, "Active")
		employee.save.assert_called_once()
		set_value.assert_any_call("Employee", "EMP-1", "status", "Active")

	def test_hajj_leave_clears_went_to_hajj(self):
		doc = self.cancelled_leave(add_days(today(), 5), add_days(today(), 8))
		_result, _employee, set_value, _enqueue, _sendemail = self.apply(doc, hajj=1)
		set_value.assert_called_once_with("Employee", "EMP-1", "went_to_hajj", False)

	def test_rerun_does_not_save_an_employee_already_active(self):
		doc = self.cancelled_leave(add_days(today(), -2), add_days(today(), 2))
		_result, employee, _set_value, _enqueue, _sendemail = self.apply(doc, employee_status="Active", runs=2)
		employee.save.assert_not_called()


class TestLeaveApplicationOverrideIsSlim(FrappeTestCase):
	def test_cancel_side_effects_left_the_override(self):
		from one_fm.overrides import leave_application as module

		cls = module.LeaveApplicationOverride
		for name in ("before_cancel", "validate_no_active_accommodation_movement", "validate_cancel"):
			self.assertNotIn(name, cls.__dict__, name)
		self.assertFalse(hasattr(module, "send_leave_cancellation_email_to_leave_approver"))

	def test_on_cancel_only_reverses_the_ledger(self):
		from one_fm.overrides.leave_application import LeaveApplicationOverride

		doc = frappe.new_doc("Leave Application")
		with patch.object(LeaveApplicationOverride, "create_leave_ledger_entry") as ledger, \
				patch("frappe.enqueue") as enqueue, patch("frappe.db.set_value") as set_value:
			doc.on_cancel()
		ledger.assert_called_once_with(submit=False)
		enqueue.assert_not_called()
		set_value.assert_not_called()


class TestWorkflowActionMasters(FrappeTestCase):
	def test_patch_creates_resubmit_and_withdraw(self):
		from one_fm.patches.v15_0.add_leave_cancellation_workflow_actions import execute

		execute()
		execute()
		for action in ("Resubmit", "Withdraw"):
			self.assertTrue(frappe.db.exists("Workflow Action Master", action), action)
