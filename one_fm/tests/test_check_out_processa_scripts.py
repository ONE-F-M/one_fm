# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Check-out process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase


SCRIPTS = {
	"Notify Automated Checkout": r'''# A check-out with no location was made for the employee, not by the employee: ask the shift's supervisor to review it.
from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

# Check-outs a supervisor made on purpose need no review.
REVIEWED_SOURCES = ["Attendance Check"]

supervisor = task_data.get("supervisor_user")
# Employees on automatic attendance never check out themselves, so nobody forgot anything.
notify = bool(
    supervisor
    and doc.source not in REVIEWED_SOURCES
    and not doc.shift_permission
    and not task_data.get("auto_attendance")
    and not task_data.get("repeat_log")
)
result["automated_checkout_notified"] = notify

if notify:
    subject = _("Automated Checkout: {0} forgot to checkout.").format(frappe.utils.escape_html(doc.employee_name or doc.employee))
    link = "<a class='btn btn-primary' href='/app/employee-checkin/{0}'>{1}</a>".format(context_docname, _("Review check out"))
    enqueue_create_notification([supervisor], {
        "type": "Alert", "document_type": context_doctype, "document_name": context_docname,
        "title": "Checkin Report", "category": "Attendance", "one_fm_mobile_app": 1,
        "subject": subject, "from_user": doc.owner, "email_content": link,
    })
''',
	"Notify Early Exit": r'''# Tell the shift's supervisor that an employee left before the shift ended, with the Issue Penalty button.
from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

# A Shift Permission in one of these states for this shift means the early exit is known.
KNOWN_PERMISSION_STATES = ["Pending Approver", "Approved"]

supervisor = task_data.get("supervisor_user")
known = doc.shift_permission or frappe.db.exists("Shift Permission", {
    "employee": doc.employee, "assigned_shift": doc.shift_assignment, "log_type": "OUT",
    "workflow_state": ["in", KNOWN_PERMISSION_STATES],
})
notify = bool(supervisor and not known and not task_data.get("auto_attendance") and not task_data.get("repeat_log"))
result["early_exit_notified"] = notify

if notify:
    subject = _("{0} has checked out early by {1}. {2}").format(
        frappe.utils.escape_html(doc.employee_name or doc.employee), task_data.get("time_off"), task_data.get("location_note") or ""
    )
    # The Notification Log form reads employee, time and shift from the id of the button.
    button = "<div class='btn btn-primary btn-danger early-punch-out' id='{0}_{1}_{2}'>{3}</div>".format(
        doc.employee, doc.time, doc.operations_shift, _("Issue Penalty")
    )
    enqueue_create_notification([supervisor], {
        "type": "Alert", "document_type": context_doctype, "document_name": context_docname,
        "subject": subject, "from_user": doc.owner, "email_content": subject + "<br><br>" + button,
    })
''',
}

SUPERVISOR = "supervisor@example.com"
NOTICE = "frappe.desk.doctype.notification_log.notification_log.enqueue_create_notification"


def run(script_name, known=None, facts=None, **values):
	"""Run a script the way the Processa engine does; returns the notice mock, the result and the permission lookup."""
	doc = frappe._dict({
		"name": "EMP-CKIN-TEST-1", "employee": "HR-EMP-TEST-1", "employee_name": "Test <b>Employee</b>",
		"owner": "employee@example.com", "log_type": "OUT", "time": "2026-11-15 15:00:00",
		"shift_assignment": "HR-SHA-TEST-1", "operations_shift": "Test Shift", **values,
	})
	# The enrich step of the map sets these facts.
	facts = {"supervisor_user": SUPERVISOR, "time_off": "2 hrs 0 mins", "location_note": "", **(facts or {})}
	names = {
		"frappe": frappe,
		"_": frappe._,
		"doc": doc,
		"task_data": facts,
		"result": {},
		"context_doctype": "Employee Checkin",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	with patch(NOTICE) as notice, patch("frappe.db.exists", return_value=known) as exists:
		exec(SCRIPTS[script_name], names)
	return notice, names["result"], exists


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestNotifyAutomatedCheckout(FrappeTestCase):
	def test_asks_the_supervisor_to_review_the_check_out(self):
		notice, result, _exists = run("Notify Automated Checkout")
		users, values = notice.call_args[0]
		self.assertEqual(users, [SUPERVISOR])
		self.assertTrue(result["automated_checkout_notified"])
		self.assertEqual(values["one_fm_mobile_app"], 1)
		self.assertIn("/app/employee-checkin/EMP-CKIN-TEST-1", values["email_content"])
		self.assertNotIn("<b>", values["subject"])

	def test_no_notice_when_nobody_forgot_or_it_was_sent(self):
		for case in (
			{"source": "Attendance Check"}, {"shift_permission": "SHP-TEST-1"}, {"facts": {"auto_attendance": True}},
			{"facts": {"repeat_log": True}}, {"facts": {"supervisor_user": ""}},
		):
			notice, result, _exists = run("Notify Automated Checkout", **case)
			notice.assert_not_called()
			self.assertFalse(result["automated_checkout_notified"], case)


class TestNotifyEarlyExit(FrappeTestCase):
	def test_button_carries_the_employee_id(self):
		notice, result, _exists = run("Notify Early Exit")
		users, values = notice.call_args[0]
		self.assertEqual(users, [SUPERVISOR])
		self.assertTrue(result["early_exit_notified"])
		self.assertIn("id='HR-EMP-TEST-1_2026-11-15 15:00:00_Test Shift'", values["email_content"])

	def test_permission_is_looked_up_on_the_same_shift_assignment(self):
		filters = run("Notify Early Exit")[2].call_args[0][1]
		self.assertEqual((filters["assigned_shift"], filters["log_type"]), ("HR-SHA-TEST-1", "OUT"))

	def test_no_notice_when_it_is_known_or_was_sent(self):
		for case in (
			{"known": "SHP-TEST-1"}, {"shift_permission": "SHP-TEST-1"}, {"facts": {"auto_attendance": True}},
			{"facts": {"repeat_log": True}}, {"facts": {"supervisor_user": ""}},
		):
			notice, result, _exists = run("Notify Early Exit", **case)
			notice.assert_not_called()
			self.assertFalse(result["early_exit_notified"], case)


class TestNoOvertimePayOnCheckout(FrappeTestCase):
	def test_employee_checkin_has_no_overtime_hook(self):
		hooks = frappe.get_hooks("doc_events").get("Employee Checkin", {})
		self.assertNotIn("on_update", hooks)

	def test_overtime_pay_code_is_gone(self):
		import one_fm.api.tasks as tasks
		import one_fm.utils as utils

		for name in (
			"create_additional_salary_for_overtime_request_for_head_office",
			"is_checkin_record_available",
			"update_employee_schedule",
			"create_additional_salary_for_ot",
		):
			self.assertFalse(hasattr(utils, name), name)
		self.assertFalse(hasattr(tasks, "automatic_checkout"))
		self.assertTrue(hasattr(tasks, "send_notification"))
