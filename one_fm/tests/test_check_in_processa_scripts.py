# Copyright (c) 2027, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Check-in process runs, and the check-in controller that calls the save rules.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

import pickle
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.api.v1 import face_recognition
from one_fm.overrides import employee_checkin as controller
from one_fm.overrides.employee import NOT_RETURNED_FROM_LEAVE

SCRIPTS = {
	"Employee Checkin - Save Rules": r'''# The rules every check-in and check-out must pass, and the shift details written on it.
# On save, one_fm calls before_insert(doc) and then validate(doc); a rule that throws refuses the record
# and the mobile app shows its text. In the Check-in and Check-out maps this step only reports that the
# rules passed, because the record is already saved by then. Change a rule or a text here.
import datetime

from hrms.hr.utils import validate_active_employee
from one_fm.utils import get_current_shift

NOT_RETURNED_STATUS = "Not Returned from Leave"
# Check-ins from this source follow the shift that is running now, not the one the phone remembered.
LIVE_SOURCE = "Mobile App"
SHIFT_FIELDS = [
    "name", "shift", "shift_type", "start_date", "start_datetime", "end_datetime", "site", "project",
    "company", "post_abbrv", "operations_role", "roster_type",
]


def before_insert(doc):
    doc.date = str(doc.time).split(" ")[0]
    if doc.shift_permission:
        doc.shift_assignment = frappe.db.get_value("Shift Permission", doc.shift_permission, "assigned_shift")
    set_shift_details(doc, find_shift(doc))


def validate(doc):
    block_not_returned_from_leave(doc)
    block_after_relieving_date(doc)
    validate_active_employee(doc.employee)
    block_duplicate_log(doc)
    set_coordinates(doc)


# ---------------------------------------------------------------- rules that refuse the record
def block_not_returned_from_leave(doc):
    if frappe.get_cached_value("Employee", doc.employee, "status") == NOT_RETURNED_STATUS:
        frappe.throw(
            _("Access Denied: Please contact your Site Supervisor to complete "
              "your Duty Resumption process before logging checkin."),
            title=_("Checkin Blocked"),
        )


def block_after_relieving_date(doc):
    # The relieving date is still a working day. A check-out may fall on the next morning.
    if doc.log_type != "IN":
        return
    relieving_date = frappe.db.get_value("Employee", doc.employee, "relieving_date")
    if relieving_date and frappe.utils.getdate(doc.time) > frappe.utils.getdate(relieving_date):
        frappe.throw(
            _("Access Denied: your relieving date was {0}, so you cannot check in after it.").format(
                frappe.utils.formatdate(relieving_date)
            ),
            title=_("Checkin Blocked"),
        )


def block_duplicate_log(doc):
    if not doc.shift_assignment:
        return
    duplicate = frappe.db.exists("Employee Checkin", {
        "employee": doc.employee, "shift_assignment": doc.shift_assignment, "time": doc.time,
        "name": ["!=", str(doc.name or "")],
    })
    if duplicate:
        frappe.throw(
            _("This employee already has a log with the same timestamp.{0}").format(
                "<Br>" + frappe.get_desk_link("Employee Checkin", duplicate)
            )
        )


# ---------------------------------------------------------------- values written on the record
def find_shift(doc):
    """The Shift Assignment this log belongs to."""
    name = doc.shift_assignment
    if doc.source == LIVE_SOURCE or not name:
        found = get_current_shift(doc.employee, attach_upcoming_shifts=True) or {}
        current = found.get("data")
        upcoming = found.get("upcoming_shifts") or []
        # Back-to-back shifts: the phone may already have picked the next one.
        chose_next = bool(name and upcoming and upcoming[0].name == name)
        if current and not chose_next:
            name = current.name
    return name and frappe.db.get_value("Shift Assignment", name, SHIFT_FIELDS, as_dict=True)


def set_shift_details(doc, shift):
    if not shift or not shift.shift_type:
        return
    doc.shift_assignment = shift.name
    doc.operations_shift = shift.shift
    doc.shift_type = doc.shift = shift.shift_type
    doc.shift_start = doc.shift_actual_start = shift.start_datetime
    doc.shift_end = doc.shift_actual_end = shift.end_datetime
    doc.operations_site = shift.site
    doc.project = shift.project
    doc.company = shift.company
    doc.post_abbrv = shift.post_abbrv
    doc.operations_role = shift.operations_role
    doc.roster_type = shift.roster_type
    doc.date = frappe.utils.getdate(shift.start_date if doc.log_type == "IN" else shift.end_datetime)
    set_late_and_early(doc, shift)


def set_late_and_early(doc, shift):
    """Late: after the start plus the entry grace. Early: before the end less the exit grace.

    An approved Shift Permission has already moved the start or the end of the Shift Assignment, so it
    needs no rule here. Do not write the permission on the employee's own log: cancelling the permission
    deletes every log that names it.
    """
    grace = frappe.get_cached_value(
        "Shift Type", shift.shift_type, ["late_entry_grace_period", "early_exit_grace_period"], as_dict=True
    )
    time = frappe.utils.get_datetime(doc.time)
    entry_limit = shift.start_datetime + datetime.timedelta(minutes=grace.late_entry_grace_period or 0)
    exit_limit = shift.end_datetime - datetime.timedelta(minutes=grace.early_exit_grace_period or 0)
    doc.late_entry = int(doc.log_type == "IN" and time > entry_limit)
    doc.early_exit = int(doc.log_type == "OUT" and time < exit_limit)


def set_coordinates(doc):
    """The app sends "latitude,longitude" in Device ID; anything else in that field is left alone."""
    if frappe.utils.flt(doc.latitude) or not doc.device_id:
        return
    parts = str(doc.device_id).split(",")
    if len(parts) != 2:
        return
    try:
        latitude, longitude = float(parts[0]), float(parts[1])
    except ValueError:
        return
    doc.latitude, doc.longitude = latitude, longitude


if bpmn_id:
    result["save_rules"] = "Passed"
''',
	"After Insert Enrich Checkin": r'''# Work out what the notices need: how late or early the log is, who supervises the shift, and how far
# from the site it was made. Used by the Check-in map and by the Check-out map. It changes no record.
from one_fm.api.doc_events import haversine
from one_fm.operations.doctype.operations_shift.operations_shift import get_shift_supervisor


def supervisor_user():
    """Shift supervisor, then site supervisor, then project manager, then the employee's Reports To."""
    person = None
    if doc.operations_shift:
        person = get_shift_supervisor(doc.operations_shift)
        if not person:
            site = frappe.db.get_value("Operations Shift", doc.operations_shift, "site")
            details = frappe.db.get_value("Operations Site", site, ["site_supervisor", "project"], as_dict=True) if site else None
            person = details and details.site_supervisor
            if not person and details and details.project:
                person = frappe.db.get_value("Project", details.project, "project_manager")
    person = person or frappe.db.get_value("Employee", doc.employee, "reports_to")
    return person and frappe.db.get_value("Employee", person, "user_id")


def location_note():
    """Compare the log with the closest active location of the shift's site."""
    site = doc.operations_shift and frappe.db.get_value("Operations Shift", doc.operations_shift, "site")
    parts = (doc.device_id or "").split(",")
    if not site or len(parts) != 2:
        return ""
    names = frappe.get_all(
        "Operations Site Location Items",
        filters={"parent": site, "parenttype": "Operations Site", "disabled": 0, "site_location": ["is", "set"]},
        pluck="site_location",
    ) or [frappe.db.get_value("Operations Site", site, "site_location")]
    closest = None
    for place in frappe.get_all(
        "Location", filters={"name": ["in", [n for n in names if n] or [""]]}, fields=["latitude", "longitude", "geofence_radius"]
    ):
        distance = haversine(place.latitude, place.longitude, parts[0], parts[1])
        if distance is not None and (closest is None or distance < closest[0]):
            closest = (distance, place.geofence_radius or 0)
    if not closest:
        return ""
    outside = int(closest[0] - closest[1])
    if outside <= 0:
        return _("Location logged is inside the site.")
    return _("Location logged is {0}m outside the site location.").format(outside)


shift_type = doc.shift_type and frappe.db.get_value(
    "Shift Type", doc.shift_type, ["enable_late_entry_marking", "enable_early_exit_marking"], as_dict=True
)
if doc.log_type == "IN":
    gap = doc.shift_actual_start and doc.time - doc.shift_actual_start
else:
    gap = doc.shift_actual_end and doc.shift_actual_end - doc.time
minutes = max(int(gap.total_seconds() // 60), 0) if gap else 0
hours, rest = divmod(minutes, 60)

result["shift_type_found"] = bool(shift_type)
result["late_notice_enabled"] = bool(shift_type and shift_type.enable_late_entry_marking)
result["early_notice_enabled"] = bool(shift_type and shift_type.enable_early_exit_marking)
result["minutes_off"] = minutes
result["time_off"] = _("{0} hrs {1} mins").format(hours, rest) if hours else _("{0} mins").format(rest)
result["supervisor_user"] = supervisor_user() or ""
result["location_note"] = location_note()
# Employees on automatic attendance do not check in themselves; their logs are made by the system.
result["auto_attendance"] = bool(frappe.db.get_value("Employee", doc.employee, "auto_attendance"))
# Another log of the same type on this shift means the supervisor was already told.
result["repeat_log"] = bool(doc.shift_assignment and frappe.db.exists("Employee Checkin", {
    "shift_assignment": doc.shift_assignment, "log_type": doc.log_type, "name": ["!=", doc.name],
    "creation": ["<", doc.creation],
}))
''',
	"After Insert Notify Late Entry": r'''# Tell the supervisors that an employee checked in late.
# 1. The shift's supervisor gets an app notice with the Issue Penalty button.
# 2. The employee's Reports To (or the supervisor of the employee's site) gets a push and an email.
from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification
from one_fm.api.api import push_notification_rest_api_for_checkin
from one_fm.processor import sendemail

SEND_PENALTY_NOTICE = True
SEND_PUSH_AND_EMAIL = True
# A Shift Permission in one of these states for the shift's day means the late arrival is known.
KNOWN_PERMISSION_STATES = ["Pending Approver", "Approved"]

facts = task_data
late = frappe.utils.cint(doc.late_entry) and facts.get("late_notice_enabled")
known = doc.shift_permission or frappe.db.exists("Shift Permission", {
    "employee": doc.employee, "assigned_shift": doc.shift_assignment, "log_type": "IN",
    "workflow_state": ["in", KNOWN_PERMISSION_STATES],
})
notify = bool(late and not known and not facts.get("auto_attendance") and not facts.get("repeat_log"))
result["late_notified"] = notify

name = frappe.utils.escape_html(doc.employee_name or doc.employee)
supervisor = facts.get("supervisor_user")

if notify and SEND_PENALTY_NOTICE and supervisor:
    subject = _("{0} has checked in late by {1}. {2}").format(name, facts.get("time_off"), facts.get("location_note"))
    # The Notification Log form reads employee, time and shift from the id of the button.
    button = "<div class='btn btn-primary btn-danger late-punch-in' id='{0}_{1}_{2}'>{3}</div>".format(
        doc.employee, doc.time, doc.operations_shift, _("Issue Penalty")
    )
    enqueue_create_notification([supervisor], {
        "type": "Alert", "document_type": context_doctype, "document_name": context_docname,
        "subject": subject, "from_user": doc.owner, "email_content": subject + "<br><br>" + button,
    })

if notify and SEND_PUSH_AND_EMAIL:
    person = frappe.db.get_value("Employee", doc.employee, ["reports_to", "site"], as_dict=True)
    recipient = person.reports_to or (person.site and frappe.db.get_value("Operations Site", person.site, "site_supervisor"))
    if recipient:
        title = _("Late Arrival Of {0}").format(doc.employee_name)
        overtime = doc.roster_type and doc.roster_type != "Basic"
        body = (_("Hello, {0} has arrived late for overtime work today.") if overtime
            else _("Hello, {0} has arrived late for work today.")).format(doc.employee_name)
        shift = frappe.db.get_value("Operations Shift", doc.operations_shift,
            ["shift_classification", "shift_number", "site", "site_location"], as_dict=True) or frappe._dict()
        rows = [
            (_("Employee Name"), name),
            (_("Shift"), "{0}-{1}".format(shift.shift_classification or "", shift.shift_number or "")),
            (_("Site"), shift.site_location or shift.site or ""),
            (_("Start Time (Shift)"), frappe.utils.format_datetime(doc.shift_actual_start, "HH:mm")),
            (_("End Time (Shift)"), frappe.utils.format_datetime(doc.shift_actual_end, "HH:mm")),
            (_("Roster Type"), doc.roster_type or "Basic"),
            (_("Time of arrival"), frappe.utils.format_datetime(doc.time, "HH:mm:ss")),
            (_("Arrival Lateness"), _("{0} late").format(facts.get("time_off"))),
        ]
        table = "".join("<tr><th align='left'>{0}</th><td>{1}</td></tr>".format(label, value) for label, value in rows)
        user = frappe.db.get_value("Employee", recipient, "user_id")
        if user:
            sendemail(recipients=user, subject=title, content="<table border='1' cellpadding='8' cellspacing='0' width='100%'>" + table + "</table>")
        # Last: it reports its own failure and never raises, so a retry does not repeat the email.
        push_notification_rest_api_for_checkin(recipient, title, body, checkin=False, arriveLate=False, checkout=False)
        result["late_recipient"] = recipient
''',
	"After Insert Send Hourly Report": r'''# A check-in that is skipped for auto attendance is an hourly report: tell the shift's supervisor.
from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

supervisor = task_data.get("supervisor_user")
result["hourly_report_sent"] = bool(supervisor)

if supervisor:
    subject = _("Hourly Report: {0} checked in at {1}. {2}").format(
        frappe.utils.escape_html(doc.employee_name or doc.employee), doc.time, task_data.get("location_note") or ""
    )
    enqueue_create_notification([supervisor], {
        "type": "Alert", "document_type": context_doctype, "document_name": context_docname,
        "subject": subject, "from_user": doc.owner, "email_content": subject,
    })
''',
}


GENERAL_TEXT = "The check-in could not be saved. Please contact support."
START = datetime(2026, 11, 15, 8)
END = datetime(2026, 11, 15, 17)
SUPERVISOR = "supervisor@example.com"
NOTICE = "frappe.desk.doctype.notification_log.notification_log.enqueue_create_notification"


def namespace(script_name, doc=None, task_data=None, bpmn_id=""):
	"""Run a script the way the Processa engine and site_rules do, and return what it defines."""
	names = {
		"frappe": frappe,
		"_": frappe._,
		"doc": doc or frappe._dict(),
		"task_data": task_data or {},
		"result": {},
		"context_doctype": "Employee Checkin",
		"context_docname": doc.name if doc else "",
		"bpmn_id": bpmn_id,
	}
	exec(SCRIPTS[script_name], names)
	return names


@contextmanager
def save_rules(**changes):
	"""The controller runs the save rules of this file, with some functions replaced."""
	rules = {**namespace(controller.SAVE_RULES), **changes}
	with patch.object(controller, "site_rules", return_value=rules):
		yield rules


def broken(*args):
	raise KeyError("secret detail")


def checkin(**values):
	return frappe._dict({
		"name": "EMP-CKIN-TEST-1", "employee": "HR-EMP-TEST-1", "employee_name": "Test <b>Employee</b>",
		"owner": "employee@example.com", "log_type": "IN", "time": START + timedelta(minutes=20), "late_entry": 1,
		"shift_assignment": "HR-SHA-TEST-1", "operations_shift": "Test Shift", "shift_type": "Test Type",
		"shift_actual_start": START, "shift_actual_end": END, "roster_type": "Basic", "creation": START, **values,
	})


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestSaveRules(FrappeTestCase):
	def setUp(self):
		self.rules = namespace(controller.SAVE_RULES)

	def flags(self, log_type, time):
		doc = frappe._dict(log_type=log_type, time=time)
		grace = frappe._dict(late_entry_grace_period=15, early_exit_grace_period=10)
		with patch("frappe.get_cached_value", return_value=grace):
			self.rules["set_late_and_early"](doc, frappe._dict(shift_type="T", start_datetime=START, end_datetime=END))
		return doc.late_entry, doc.early_exit

	def test_late_starts_after_the_entry_grace(self):
		self.assertEqual(self.flags("IN", START + timedelta(minutes=15)), (0, 0))
		self.assertEqual(self.flags("IN", START + timedelta(minutes=15, seconds=1)), (1, 0))

	def test_early_ends_at_the_exit_grace(self):
		self.assertEqual(self.flags("OUT", END - timedelta(minutes=10)), (0, 0))
		self.assertEqual(self.flags("OUT", END - timedelta(minutes=10, seconds=1)), (0, 1))

	def found_shift(self, sent, source="Mobile App", upcoming="NEXT"):
		live = {"data": frappe._dict(name="NOW"), "upcoming_shifts": [frappe._dict(name=upcoming)]}
		rules = {**self.rules}
		rules["find_shift"].__globals__["get_current_shift"] = lambda *args, **kwargs: live
		with patch("frappe.db.get_value", side_effect=lambda doctype, name, *args, **kwargs: name):
			return rules["find_shift"](frappe._dict(employee="E", shift_assignment=sent, source=source))

	def test_app_log_follows_the_running_shift_unless_the_next_one_was_chosen(self):
		self.assertEqual(self.found_shift("YESTERDAY"), "NOW")
		self.assertEqual(self.found_shift("NEXT"), "NEXT")
		self.assertEqual(self.found_shift(None), "NOW")
		self.assertEqual(self.found_shift("YESTERDAY", source="Attendance Check"), "YESTERDAY")

	def test_coordinates_come_from_the_device_id(self):
		for device_id, latitude in (("29.3, 47.9", 29.3), ("GATE-7", None), ("a,b", None), (None, None)):
			doc = frappe._dict(device_id=device_id)
			self.rules["set_coordinates"](doc)
			self.assertEqual(doc.latitude, latitude, device_id)


class TestController(FrappeTestCase):
	def setUp(self):
		frappe.db.savepoint("check_in_test")
		self.addCleanup(frappe.db.rollback, save_point="check_in_test")
		self.employee = "TEST-CHECKIN-1"
		self.addCleanup(frappe.clear_document_cache, "Employee", self.employee)
		frappe.get_doc({
			"doctype": "Employee", "name": self.employee, "employee_id": self.employee, "employee_name": "Check In Rules",
			"first_name": "Check In Rules", "status": "Active", "company": frappe.db.get_value("Company", {}),
		}).db_insert()

	def log(self, **values):
		return frappe.get_doc({
			"doctype": "Employee Checkin", "employee": self.employee, "log_type": "OUT", "time": "2026-11-15 17:00:00", **values,
		})

	def refusal(self, doc):
		with self.assertRaises(frappe.ValidationError) as error:
			doc.insert(ignore_permissions=True)
		self.assertFalse(frappe.db.exists("Employee Checkin", {"employee": self.employee}))
		return str(error.exception)

	def test_save_does_not_commit_and_leaves_no_state_behind(self):
		before = frappe.flags.bpmn_queue_document_starts
		with save_rules(), patch.object(frappe.db, "commit") as commit:
			doc = self.log()
			doc.insert(ignore_permissions=True)
		commit.assert_not_called()
		self.assertEqual(frappe.flags.bpmn_queue_document_starts, before)
		pickle.dumps(doc)

	def test_rules_are_loaded_once_for_an_insert(self):
		with save_rules():
			self.log().insert(ignore_permissions=True)
			self.assertEqual(controller.site_rules.call_count, 1)

	def test_maps_start_in_the_background(self):
		seen = []
		with save_rules(), patch(
			"processa.processa_engine.triggers._find_matching_models",
			side_effect=lambda doctype, event: seen.append((doctype, event, frappe.flags.bpmn_queue_document_starts)) or [],
		):
			self.log().insert(ignore_permissions=True)
		self.assertIn(("Employee Checkin", "After Insert", True), seen)

	def test_missing_script_refuses_with_the_general_text(self):
		with patch.object(controller, "site_rules", return_value=None):
			self.assertEqual(self.refusal(self.log()), GENERAL_TEXT)

	def test_unapproved_script_refuses_with_the_general_text(self):
		with patch.object(controller, "site_rules", side_effect=frappe.ValidationError("BPMN Script was blocked")):
			self.assertEqual(self.refusal(self.log()), GENERAL_TEXT)

	def test_broken_rule_refuses_with_the_general_text(self):
		with save_rules(validate=broken):
			self.assertEqual(self.refusal(self.log()), GENERAL_TEXT)

	def test_failed_shift_details_still_save_the_log(self):
		with save_rules(before_insert=broken), patch("frappe.log_error") as log_error:
			self.assertTrue(self.log().insert(ignore_permissions=True).name)
		log_error.assert_called_once_with(title="Employee Checkin shift details", defer_insert=True)

	def test_same_log_twice_is_refused(self):
		first, second = self.log(name="TEST-CHECKIN-LOG", shift_assignment="SA-TEST"), self.log(shift_assignment="SA-TEST")
		first.db_insert()
		with save_rules() as rules, self.assertRaisesRegex(frappe.ValidationError, "already has a log with the same timestamp"):
			rules["block_duplicate_log"](second)

	def app_call(self):
		"""The mobile app checks the employee out; face recognition is off."""
		frappe.local.response = frappe._dict()
		with (
			save_rules(),
			patch.object(frappe, "request", SimpleNamespace(files={}), create=True),
			patch.object(frappe.db, "commit"),
			patch.object(face_recognition, "check_own_employee", return_value=True),
			patch.object(face_recognition, "get_video_extension", return_value=".mp4"),
			patch.object(frappe.db, "get_single_value", return_value=0),
		):
			face_recognition.verify_checkin_checkout(
				employee_id="TEST-CHECKIN-1", log_type="OUT", latitude="29.3", longitude="47.9"
			)
		return frappe.local.response

	def test_app_gets_the_saved_log(self):
		answer = self.app_call()
		self.assertEqual((answer.status_code, answer.message), (201, "Success"), answer.get("error"))
		self.assertEqual((answer.data["latitude"], answer.data["longitude"]), (29.3, 47.9))

	def test_app_gets_the_text_of_a_refused_log_and_no_row_is_left(self):
		frappe.db.set_value("Employee", self.employee, "status", NOT_RETURNED_FROM_LEAVE)
		frappe.clear_document_cache("Employee", self.employee)
		answer = self.app_call()
		self.assertEqual((answer.status_code, answer.message), (500, "Something Went Wrong"))
		self.assertEqual(
			answer.error,
			"Access Denied: Please contact your Site Supervisor to complete your Duty Resumption process before logging checkin.",
		)
		self.assertFalse(frappe.db.exists("Employee Checkin", {"employee": self.employee}))


class TestNotices(FrappeTestCase):
	def late(self, known=None, **facts):
		"""(notices, emails, pushes) of the late entry script."""
		facts = {"late_notice_enabled": True, "supervisor_user": SUPERVISOR, "time_off": "20 mins", "location_note": "", **facts}
		person = frappe._dict(reports_to="HR-EMP-BOSS", site=None)

		def get_value(doctype, name, fields, **kwargs):
			if doctype == "Employee":
				return "boss@example.com" if fields == "user_id" else person
			return None

		with (
			patch(NOTICE) as notice,
			patch("one_fm.processor.sendemail") as email,
			patch("one_fm.api.api.push_notification_rest_api_for_checkin") as push,
			patch("frappe.db.exists", return_value=known),
			patch("frappe.db.get_value", side_effect=get_value),
		):
			namespace("After Insert Notify Late Entry", checkin(), facts, "test")
		return notice, email, push

	def test_late_log_tells_the_supervisor_and_reports_to(self):
		notice, email, push = self.late()
		users, values = notice.call_args[0]
		self.assertEqual(users, [SUPERVISOR])
		self.assertIn("id='HR-EMP-TEST-1_2026-11-15 08:20:00_Test Shift'", values["email_content"])
		self.assertNotIn("<b>", values["subject"])
		self.assertEqual(email.call_args[1]["recipients"], "boss@example.com")
		self.assertEqual(push.call_args[0][0], "HR-EMP-BOSS")

	def test_no_late_notice_when_it_is_known_repeated_or_switched_off(self):
		for case in ({"known": "SHP-1"}, {"auto_attendance": True}, {"repeat_log": True}, {"late_notice_enabled": False}):
			for channel in self.late(**case):
				channel.assert_not_called()

	def test_hourly_report_goes_to_the_supervisor(self):
		with patch(NOTICE) as notice:
			namespace("After Insert Send Hourly Report", checkin(), {"supervisor_user": SUPERVISOR}, "test")
			namespace("After Insert Send Hourly Report", checkin(), {"supervisor_user": ""}, "test")
		notice.assert_called_once()
		self.assertIn("Hourly Report", notice.call_args[0][1]["subject"])

	def test_enrichment_measures_from_the_shift_start_or_end(self):
		switches = frappe._dict(enable_late_entry_marking=1, enable_early_exit_marking=0)

		def facts(**values):
			with (
				patch("frappe.db.get_value", side_effect=lambda doctype, *args, **kwargs: switches if doctype == "Shift Type" else None),
				patch("frappe.db.exists", return_value=None),
			):
				return namespace("After Insert Enrich Checkin", checkin(operations_shift=None, **values), bpmn_id="test")["result"]

		late = facts(time=START + timedelta(minutes=80))
		self.assertEqual((late["minutes_off"], late["time_off"]), (80, "1 hrs 20 mins"))
		self.assertEqual((late["late_notice_enabled"], late["early_notice_enabled"]), (True, False))
		self.assertEqual(facts(log_type="OUT", time=END - timedelta(minutes=12))["minutes_off"], 12)
