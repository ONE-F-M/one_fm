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
	"Notify Automated Checkout": """# Tells the supervisor an employee forgot to check out and the log was made for them.
from one_fm.api.doc_events import get_notification_user
from one_fm.api.tasks import send_notification

is_automated_checkout = (
	doc.log_type == "OUT"
	and not doc.device_id
	and not doc.shift_permission
	and doc.source != "Attendance Check"
	and not doc.skip_auto_attendance
)

if is_automated_checkout:
	subject = frappe._("Automated Checkout: {0} forgot to checkout.").format(doc.employee_name)
	message = frappe._("<a class=\\"btn btn-primary\\" href=\\"/app/employee-checkin/{0}\\">Review check out</a>&nbsp;").format(doc.name)
	send_notification("Checkin Report", subject, message, "Attendance", [get_notification_user(doc, doc.employee)])
""",
	"Notify Early Exit": """# Tells the supervisor an employee checked out early on a Shift Type with Enable Early Exit Marking.
from one_fm.api.doc_events import get_notification_user, validate_location
from one_fm.operations.doctype.operations_site.operations_site import create_notification_log

shift_type = None
if doc.shift_type:
	shift_type = frappe.db.get_value("Shift Type", doc.shift_type, ["enable_exit_grace_period", "early_exit_grace_period"], as_dict=True)

is_early_exit = False
if doc.log_type == "OUT" and doc.device_id and doc.shift_assignment and doc.shift_actual_end and shift_type and shift_type.enable_exit_grace_period:
	earliest_on_time = frappe.utils.add_to_date(doc.shift_actual_end, minutes=-int(shift_type.early_exit_grace_period or 0))
	earlier_log = frappe.db.exists("Employee Checkin", {
		"shift_assignment": doc.shift_assignment,
		"log_type": "OUT",
		"skip_auto_attendance": 0,
		"name": ["!=", doc.name],
	})
	is_early_exit = not earlier_log and frappe.utils.get_datetime(doc.time) < frappe.utils.get_datetime(earliest_on_time)

if is_early_exit:
	distance, radius = validate_location(doc)
	if distance <= radius:
		location = frappe._("Location logged is inside the site.")
	else:
		location = frappe._("Location logged is {0}m outside the site location.").format(int(distance) - radius)
	minutes = int(frappe.utils.time_diff_in_seconds(doc.shift_actual_end, doc.time) // 60)
	early = "{0} hrs {1} mins".format(minutes // 60, minutes % 60) if minutes >= 60 else "{0} mins".format(minutes)
	subject = frappe._("{0} has checked out early by {1}. {2}").format(doc.employee_name, early, location)
	button_id = "{0}_{1}_{2}".format(doc.employee, doc.time, doc.operations_shift)
	message = frappe._("{0} has checked out early by {1}. {2} <br><br><div class='btn btn-primary btn-danger early-punch-out' id='{3}'>Issue Penalty</div>").format(doc.employee_name, early, location, button_id)
	create_notification_log(subject, message, [get_notification_user(doc, doc.employee)], doc)
""",
}


def run(script_name, doc):
	"""Run a script the way the Processa engine does."""
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": {},
		"result": {},
		"context_doctype": "Employee Checkin",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	with patch("frappe.msgprint"):
		exec(SCRIPTS[script_name], namespace)


def checkin(**kw):
	values = {
		"doctype": "Employee Checkin",
		"name": "HR-EMP-CHKIN-TEST-1",
		"employee": "HR-EMP-00001",
		"employee_name": "Test Employee",
		"log_type": "OUT",
		"device_id": "",
		"source": "",
		"shift_permission": "",
		"skip_auto_attendance": 0,
		"shift_type": "Test Shift Type",
		"shift_assignment": "HR-SHA-TEST-1",
		"operations_shift": "Test Operations Shift",
		"shift_actual_end": "2026-01-01 17:00:00",
		"time": "2026-01-01 15:00:00",
	}
	values.update(kw)
	return frappe._dict(values)


SHIFT_TYPE = frappe._dict(enable_exit_grace_period=1, early_exit_grace_period=15)
NOTIFY_USER = "supervisor@example.com"
SEND = "one_fm.api.tasks.send_notification"
LOG = "one_fm.operations.doctype.operations_site.operations_site.create_notification_log"
SUPERVISOR = "one_fm.api.doc_events.get_notification_user"
LOCATION = "one_fm.api.doc_events.validate_location"


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


@patch(SUPERVISOR, return_value=NOTIFY_USER)
@patch(SEND)
class TestNotifyAutomatedCheckout(FrappeTestCase):
	def test_notifies_for_a_log_made_for_the_employee(self, send, _supervisor):
		run("Notify Automated Checkout", checkin())
		send.assert_called_once()
		self.assertEqual(send.call_args[0][4], [NOTIFY_USER])

	def test_skips_an_attendance_check_log(self, send, _supervisor):
		run("Notify Automated Checkout", checkin(source="Attendance Check"))
		send.assert_not_called()

	def test_skips_a_shift_permission_log(self, send, _supervisor):
		run("Notify Automated Checkout", checkin(shift_permission="SHP-TEST-1"))
		send.assert_not_called()

	def test_skips_an_automatic_attendance_log(self, send, _supervisor):
		run("Notify Automated Checkout", checkin(skip_auto_attendance=1))
		send.assert_not_called()

	def test_skips_a_check_out_made_on_a_device(self, send, _supervisor):
		run("Notify Automated Checkout", checkin(device_id="29.37,47.97"))
		send.assert_not_called()

	def test_skips_a_check_in(self, send, _supervisor):
		run("Notify Automated Checkout", checkin(log_type="IN"))
		send.assert_not_called()


@patch(SUPERVISOR, return_value=NOTIFY_USER)
@patch(LOCATION, return_value=(5, 10))
@patch(LOG)
class TestNotifyEarlyExit(FrappeTestCase):
	def early(self, notify, exists=None, shift_type=SHIFT_TYPE, **kw):
		with patch("frappe.db.get_value", return_value=shift_type), patch("frappe.db.exists", return_value=exists) as found:
			run("Notify Early Exit", checkin(device_id="29.37,47.97", **kw))
		return found

	def test_button_carries_the_employee_id(self, notify, _location, _supervisor):
		self.early(notify)
		notify.assert_called_once()
		message = notify.call_args[0][1]
		self.assertIn("id='HR-EMP-00001_2026-01-01 15:00:00_Test Operations Shift'", message)
		self.assertNotIn("Test Employee_", message)

	def test_earlier_log_is_looked_up_on_the_same_shift_assignment_only(self, notify, _location, _supervisor):
		found = self.early(notify)
		filters = found.call_args[0][1]
		self.assertEqual(filters["shift_assignment"], "HR-SHA-TEST-1")
		self.assertNotIn("shift_type", filters)

	def test_earlier_log_on_the_shift_assignment_stops_the_notice(self, notify, _location, _supervisor):
		self.early(notify, exists="HR-EMP-CHKIN-TEST-0")
		notify.assert_not_called()

	def test_skips_a_shift_type_without_early_exit_marking(self, notify, _location, _supervisor):
		self.early(notify, shift_type=frappe._dict(enable_exit_grace_period=0, early_exit_grace_period=15))
		notify.assert_not_called()

	def test_skips_a_check_out_inside_the_grace_period(self, notify, _location, _supervisor):
		self.early(notify, time="2026-01-01 16:50:00")
		notify.assert_not_called()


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
