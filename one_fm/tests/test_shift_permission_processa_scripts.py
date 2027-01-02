# Copyright (c) 2027, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Shift Permission Lifecycle process runs as script tasks, and its retire patch.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, get_datetime, getdate

from one_fm.patches.v15_0 import retire_shift_permission_workflow
from one_fm.tests.test_check_in_processa_scripts import save_rules

DOCTYPE = "Shift Permission"
DAY, NIGHT = "_Test Shift Permission Day", "_Test Shift Permission Night"

SCRIPTS = {
	"Shift Permission - Adjust Shift Times": '''# Put the permitted time on the Shift Assignment and its check-in; add the check-in when there is none.
# Safe to run again. Saving a check-in commits, so check-ins are added last.
import datetime

arriving = doc.log_type == "IN"
permitted_time = doc.arrival_time if arriving else doc.leaving_time
shift = frappe.get_doc("Shift Assignment", doc.assigned_shift)


def permitted_moment():
    """The permitted time on the permission date, or on the next day when a night shift passed midnight."""
    start_time, end_time = frappe.db.get_value("Shift Type", shift.shift_type, ["start_time", "end_time"])
    next_day = end_time < start_time and permitted_time <= end_time
    midnight = datetime.datetime.combine(frappe.utils.getdate(doc.date), datetime.time())
    return (midnight + permitted_time + datetime.timedelta(days=1 if next_day else 0)).replace(microsecond=0)


def add_checkin(log_type, time, **values):
    checkin = frappe.new_doc("Employee Checkin")
    checkin.update({"employee": doc.employee, "log_type": log_type, "time": time, "skip_auto_attendance": 0, **values})
    # The permitted time stands: no location or duplicate check, and the record is dated at the shift, not at now.
    checkin.flags.ignore_validate = True
    if values:
        checkin.flags.backdated_creation = f"{time}.000000" if arriving else f"{time}.999999"
    checkin.insert(ignore_permissions=True)


def add_missing_checkins(moment):
    if frappe.db.exists("Employee Checkin", {"employee": doc.employee, "shift_permission": doc.name}):
        return
    last_log = frappe.get_all(
        "Employee Checkin",
        filters=[["employee", "=", doc.employee], ["time", ">=", shift.start_datetime], ["time", "<=", shift.end_datetime]],
        fields=["log_type", "time"],
        order_by="time desc",
        limit=1,
    )
    if last_log and last_log[0].log_type == doc.log_type:
        add_checkin("OUT" if arriving else "IN", last_log[0].time)
    add_checkin(doc.log_type, moment, actual_time=moment, shift_permission=doc.name, shift_assignment=shift.name)


if permitted_time is not None:
    moment = permitted_moment()
    assignment_field, checkin_field, late_field = (
        ("start_datetime", "shift_actual_start", "late_entry") if arriving else ("end_datetime", "shift_actual_end", "early_exit")
    )
    shift.set(assignment_field, moment)
    frappe.db.set_value("Shift Assignment", shift.name, assignment_field, moment)
    own_checkin = {"shift_assignment": shift.name, "log_type": doc.log_type}
    if frappe.db.exists("Employee Checkin", own_checkin):
        frappe.db.set_value("Employee Checkin", own_checkin, {checkin_field: moment, late_field: 0})
    else:
        add_missing_checkins(moment)

result["shift_times_adjusted"] = permitted_time is not None
''',
	"Shift Permission - Block Duplicate": '''# Refuse a second Shift Permission of the same type for a shift that already has one waiting for approval.
waiting = frappe.db.exists("Shift Permission", {
    "employee": doc.employee,
    "date": doc.date,
    "assigned_shift": doc.assigned_shift,
    "log_type": doc.log_type,
    "workflow_state": "Pending Approver",
    "docstatus": 0,
    "name": ["!=", doc.name],
})
if waiting:
    frappe.throw(_("{0} has already applied for permission on {1}.").format(doc.emp_name, frappe.utils.format_date(doc.date)))

result["is_duplicate"] = False
''',
	"Shift Permission - Check Cancel Request": '''# Refuse to cancel an approved Shift Permission for a past date, or for anyone but its employee, its approver or a System Manager.
user = frappe.session.user
employee_user = frappe.db.get_value("Employee", doc.employee, "user_id")

if doc.workflow_state != "Approved":
    frappe.throw(_("Only an approved Shift Permission can be cancelled."))
if user not in (employee_user, doc.approver_user_id, "Administrator") and "System Manager" not in frappe.get_roles():
    frappe.throw(_("Only the employee or the approver can cancel this Shift Permission."))
if frappe.utils.getdate(doc.date) < frappe.utils.getdate():
    frappe.throw(_("Cannot cancel shift permission for a past date."))

result["cancel_checked"] = True
''',
	"Shift Permission - Check Existing Attendance": '''# Refuse a Shift Permission for a date the employee already has submitted Attendance on.
attendance = frappe.db.exists("Attendance", {"employee": doc.employee, "attendance_date": doc.date, "docstatus": 1})
if attendance:
    frappe.throw(_("Attendance {0} already exists for {1} on {2}").format(attendance, doc.emp_name, frappe.utils.format_date(doc.date)))

result["attendance_conflict"] = False
''',
	"Shift Permission - Check Permission Date": '''# Refuse a Shift Permission for a past date.
if frappe.utils.getdate(doc.date) < frappe.utils.getdate() and frappe.session.user != "Administrator":
    if task_data.get("action"):
        frappe.throw(_("Please note that shift permission can not be updated to a past date"))
    frappe.throw(_("Please note that shift permission can not be created for past date"))

result["permission_date_valid"] = True
''',
	"Shift Permission - Check Shift Covers Date": '''# Refuse the step when the Shift Assignment on the Shift Permission is not the one of its date.
# Approval writes the permitted time on that Shift Assignment, so a wrong one would be damaged.
getdate = frappe.utils.getdate
assignment = frappe.db.get_value("Shift Assignment", doc.assigned_shift, ["employee", "start_date", "end_date", "docstatus"], as_dict=True)

if not assignment or assignment.docstatus == 2 or assignment.employee != doc.employee:
    frappe.throw(_("Shift Assignment {0} is no longer valid for {1}. Please reselect the date so the correct shift is fetched.").format(doc.assigned_shift, doc.emp_name))
if not getdate(assignment.start_date) <= getdate(doc.date) <= getdate(assignment.end_date or assignment.start_date):
    frappe.throw(_("Shift Assignment {0} does not cover {1}. Please reselect the date so the correct shift is fetched.").format(doc.assigned_shift, frappe.utils.format_date(doc.date)))

result["shift_covers_date"] = True
''',
	"Shift Permission - Check Shift Details": '''# Refuse the step when the Shift Permission has no shift details or no approver who can act on it.
submitting = task_data.get("action") == "Submit for Review"

if not (doc.assigned_shift and doc.shift and doc.shift_supervisor and doc.shift_type):
    frappe.throw(_("Shift details are missing. Please make sure date is correct."))
if not frappe.db.get_value("Employee", doc.shift_supervisor, "user_id"):
    frappe.throw(_("The approver {0} has no user account, so nobody could approve this Shift Permission.").format(doc.approver_name or doc.shift_supervisor))

# The Submitted? gateway reads this after the checks.
result["submitting"] = submitting
''',
	"Shift Permission - Tell Approver": '''# Push the request to the approver's mobile app and remind the employee to check in or out.
arriving = doc.log_type == "IN"
permitted_time = doc.arrival_time if arriving else doc.leaving_time
message = _("{0} asks to arrive late at {1} on {2}.") if arriving else _("{0} asks to leave early at {1} on {2}.")

frappe.enqueue(
    "one_fm.utils.send_push_notification",
    queue="short",
    enqueue_after_commit=True,
    employee_id=doc.shift_supervisor,
    title=_("Shift Permission for approval"),
    body=message.format(doc.emp_name, frappe.utils.format_time(permitted_time) if permitted_time is not None else "", frappe.utils.format_date(doc.date)),
    data={"url": f"/app/shift-permission/{doc.name}"},
)
frappe.msgprint(
    _("Please ensure checkin once arriving the site!") if arriving else _("Please ensure checkout before leaving the site!"),
    alert=True,
    indicator="orange",
)
result["approver_told"] = True
''',
	"Shift Permission - Tell Employee Decision": '''# Tell the employee the decision: a push to the mobile app and a Notification Log.
approved = doc.workflow_state == "Approved"
decision = _("Approved") if approved else _("Rejected")
frappe.enqueue(
    "one_fm.utils.send_push_notification",
    queue="short",
    enqueue_after_commit=True,
    employee_id=doc.employee,
    title=_("Shift Permission {0}").format(decision),
    body=_("Your Shift Permission for {0} was {1} by {2}.").format(frappe.utils.format_date(doc.date), decision.lower(), doc.approver_name),
    data={"url": f"/app/shift-permission/{doc.name}"},
)

subject = _("Your shift permission {0} has been {1} by {2}").format(doc.name, decision, doc.approver_name)
if approved:
    message = subject
elif doc.log_type == "IN":
    message = _("Your shift permission has been rejected, Please checkin once you arrive to the site before [half way mark] or your attendance will be marked absent!")
else:
    message = _("Your shift permission has been rejected, Please make sure to checkout!")

employee_user = frappe.db.get_value("Employee", doc.employee, "user_id")
if employee_user:
    frappe.get_doc({
        "doctype": "Notification Log",
        "one_fm_mobile_app": 1,
        "subject": subject,
        "email_content": message,
        "for_user": employee_user,
        "from_user": frappe.session.user,
        "document_type": doc.doctype,
        "document_name": doc.name,
    }).insert(ignore_permissions=True)

result["employee_told"] = True
''',
	"Shift Permission - Tell Owner Returned": '''# Tell the person who made the Shift Permission that it was returned to Draft.
frappe.get_doc({
    "doctype": "Notification Log",
    "type": "Alert",
    "one_fm_mobile_app": 1,
    "subject": _("Shift Permission: {0} has been returned to Draft. Please check and review.").format(doc.name),
    "for_user": doc.owner,
    "from_user": frappe.session.user,
    "document_type": doc.doctype,
    "document_name": doc.name,
}).insert(ignore_permissions=True)
result["owner_told"] = True
''',
	"Shift Permission - Undo Shift Times": '''# Delete the check-in the Shift Permission added and put the normal shift time back on the Shift Assignment.
import datetime

for name in frappe.get_all("Employee Checkin", {"employee": doc.employee, "shift_permission": doc.name}, pluck="name"):
    frappe.delete_doc("Employee Checkin", name, ignore_permissions=True)

shift = frappe.db.get_value("Shift Assignment", doc.assigned_shift, ["name", "shift_type", "start_date"], as_dict=True)
if shift and shift.shift_type:
    start_time, end_time = frappe.db.get_value("Shift Type", shift.shift_type, ["start_time", "end_time"])
    midnight = datetime.datetime.combine(shift.start_date, datetime.time())
    # Only the side this permission changed: a second permission may hold the other one.
    if doc.log_type == "IN":
        frappe.db.set_value("Shift Assignment", shift.name, "start_datetime", midnight + start_time)
    else:
        next_day = datetime.timedelta(days=1 if end_time < start_time else 0)
        frappe.db.set_value("Shift Assignment", shift.name, "end_datetime", midnight + end_time + next_day)

result["shift_times_restored"] = True
''',
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	exec(
		SCRIPTS[f"Shift Permission - {script_name}"],
		{
			"frappe": frappe,
			"_": frappe._,
			"doc": doc,
			"task_data": task_data,
			"result": result,
			"context_doctype": DOCTYPE,
			"context_docname": doc.name,
			"bpmn_id": "test",
		},
	)
	return result


def at(time, day=None):
	return get_datetime(f"{getdate(day)} {time}")


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class ShiftPermissionScriptCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# Saving an Employee Checkin commits; keep every write inside the class rollback.
		patcher = patch("frappe.db.commit")
		patcher.start()
		cls.addClassCleanup(patcher.stop)
		cls.today, cls.tomorrow, cls.yesterday = getdate(), add_days(getdate(), 1), add_days(getdate(), -1)
		employees = frappe.get_all(
			"Employee",
			{"status": "Active", "user_id": ["is", "set"], "shift": ["is", "set"], "relieving_date": ["is", "not set"]},
			["name", "employee_name", "user_id", "company", "shift"],
			order_by="name",
			limit=2,
		)
		if len(employees) < 2:
			raise unittest.SkipTest("Needs two active employees with a user and a shift")
		cls.employee, cls.approver = employees
		for name, start, end in ((DAY, "08:00:00", "17:00:00"), (NIGHT, "20:00:00", "05:00:00")):
			if not frappe.db.exists("Shift Type", name):
				row = frappe.new_doc("Shift Type")
				row.update({"start_time": start, "end_time": end})
				row.name = name
				row.db_insert()
		start, end = add_days(cls.today, -3), add_days(cls.today, 3)
		for doctype, field in (("Shift Assignment", "start_date"), ("Attendance", "attendance_date"), (DOCTYPE, "date")):
			frappe.db.delete(doctype, {"employee": cls.employee.name, field: ["between", [start, end]]})
		frappe.db.delete("Employee Checkin", {"employee": cls.employee.name, "time": [">=", start]})

	def setUp(self):
		super().setUp()
		patcher = patch("frappe.enqueue")
		self.enqueue = patcher.start()
		self.addCleanup(patcher.stop)
		frappe.db.savepoint("shift_permission_test")
		self.addCleanup(frappe.db.rollback, save_point="shift_permission_test")

	def insert_row(self, doctype, **values):
		"""A row written straight to the table, without controllers or processes."""
		doc = frappe.new_doc(doctype)
		doc.update(values)
		doc.name = f"_T-{frappe.generate_hash(length=10)}"
		doc.db_insert()
		return frappe.get_doc(doctype, doc.name)

	def assignment(self, shift_type=DAY, day=None, **values):
		day = getdate(day)
		start, end = (at("08:00:00", day), at("17:00:00", day)) if shift_type == DAY else (at("20:00:00", day), at("05:00:00", add_days(day, 1)))
		return self.insert_row("Shift Assignment", **{
			"employee": self.employee.name, "company": self.employee.company, "start_date": day, "shift": self.employee.shift,
			"shift_type": shift_type, "roster_type": "Basic", "status": "Active", "docstatus": 1,
			"start_datetime": start, "end_datetime": end, **values,
		}).name

	def permission(self, assigned_shift, log_type="IN", **values):
		return self.insert_row(DOCTYPE, **{
			"employee": self.employee.name, "emp_name": self.employee.employee_name, "date": self.today, "log_type": log_type,
			"assigned_shift": assigned_shift, "shift": self.employee.shift, "shift_type": DAY, "reason": "Test",
			"shift_supervisor": self.approver.name, "approver_name": self.approver.employee_name, "approver_user_id": self.approver.user_id,
			"arrival_time": "10:00:00", "leaving_time": "15:00:00", "workflow_state": "Draft", **values,
		})

	def checkin(self, log_type, time, **values):
		return self.insert_row("Employee Checkin", employee=self.employee.name, log_type=log_type, time=time, **values).name

	def hours(self, name):
		return frappe.db.get_value("Shift Assignment", name, ["start_datetime", "end_datetime"])


class TestChecks(ShiftPermissionScriptCase):
	def assert_refused(self, words, script_name, doc, **task_data):
		with self.assertRaisesRegex(frappe.ValidationError, words):
			run(script_name, doc, **task_data)

	def test_shift_details_and_an_approver_with_a_user_are_needed(self):
		name = self.assignment()
		doc = self.permission(name)
		self.assertFalse(run("Check Shift Details", doc)["submitting"])
		self.assertTrue(run("Check Shift Details", doc, action="Submit for Review")["submitting"])
		self.assert_refused("Shift details are missing", "Check Shift Details", self.permission(name, shift_type=None))
		frappe.db.set_value("Employee", self.approver.name, "user_id", None)
		self.assert_refused("no user account", "Check Shift Details", doc)

	def test_the_shift_must_be_the_employees_and_cover_the_date(self):
		name = self.assignment()
		self.assertTrue(run("Check Shift Covers Date", self.permission(name))["shift_covers_date"])
		self.assert_refused("does not cover", "Check Shift Covers Date", self.permission(name, date=self.tomorrow))
		frappe.db.set_value("Shift Assignment", name, "docstatus", 2)
		self.assert_refused("no longer valid", "Check Shift Covers Date", self.permission(name))

	def test_a_past_date_is_refused_except_for_administrator(self):
		doc = self.permission(self.assignment(), date=self.yesterday)
		run("Check Permission Date", doc)
		with self.set_user(self.employee.user_id):
			self.assert_refused("created for past date", "Check Permission Date", doc)
			self.assert_refused("updated to a past date", "Check Permission Date", doc, action="Submit for Review")

	def test_a_second_waiting_permission_of_the_same_type_is_refused(self):
		name = self.assignment()
		first = self.permission(name, workflow_state="Pending Approver")
		run("Block Duplicate", first)
		run("Block Duplicate", self.permission(name, "OUT"))
		self.assert_refused("already applied", "Block Duplicate", self.permission(name))

	def test_submitted_attendance_on_the_date_is_refused(self):
		doc = self.permission(self.assignment())
		run("Check Existing Attendance", doc)
		self.insert_row("Attendance", employee=self.employee.name, attendance_date=self.today, status="Present", docstatus=1)
		self.assert_refused("already exists", "Check Existing Attendance", doc)


class TestAdjustShiftTimes(ShiftPermissionScriptCase):
	def setUp(self):
		super().setUp()
		self.enterContext(save_rules())

	def added(self, doc):
		return frappe.get_all(
			"Employee Checkin", {"shift_permission": doc.name}, ["log_type", "time", "actual_time", "creation", "shift_assignment"]
		)

	def test_a_missing_check_in_is_added_once_dated_at_the_shift(self):
		from one_fm.overrides.employee_checkin import EmployeeCheckinOverride

		name = self.assignment()
		doc = self.permission(name)
		# The background job updates the same row, so a second write after the insert can fail.
		with patch.object(EmployeeCheckinOverride, "db_set", side_effect=AssertionError("check-in rewritten")):
			run("Adjust Shift Times", doc)
			run("Adjust Shift Times", doc)
		moment = at("10:00:00")
		self.assertEqual(self.hours(name), (moment, at("17:00:00")))
		self.assertEqual(
			self.added(doc),
			[{"log_type": "IN", "time": moment, "actual_time": moment, "creation": moment, "shift_assignment": name}],
		)

	def test_an_existing_check_in_or_out_loses_its_mark(self):
		name = self.assignment()
		for log_type, time, permitted, field, mark in (
			("IN", "09:30:00", "10:00:00", "shift_actual_start", "late_entry"),
			("OUT", "16:00:00", "15:00:00", "shift_actual_end", "early_exit"),
		):
			checkin = self.checkin(log_type, at(time), shift_assignment=name, **{mark: 1})
			doc = self.permission(name, log_type)
			run("Adjust Shift Times", doc)
			self.assertEqual(frappe.db.get_value("Employee Checkin", checkin, [field, mark]), (at(permitted), 0))
			self.assertEqual(self.added(doc), [])
		self.assertEqual(self.hours(name), (at("10:00:00"), at("15:00:00")))

	def test_the_opposite_log_is_added_when_the_last_one_is_of_the_same_type(self):
		self.checkin("OUT", at("14:00:00"))
		run("Adjust Shift Times", self.permission(self.assignment(), "OUT"))
		logs = frappe.get_all(
			"Employee Checkin", {"employee": self.employee.name, "time": [">=", self.today]}, pluck="log_type", order_by="log_type"
		)
		self.assertEqual(logs, ["IN", "OUT", "OUT"])

	def test_a_night_shift_time_past_midnight_is_on_the_next_day(self):
		name = self.assignment(NIGHT)
		run("Adjust Shift Times", self.permission(name, "OUT", leaving_time="02:00:00"))
		self.assertEqual(self.hours(name), (at("20:00:00"), at("02:00:00", self.tomorrow)))

	def test_without_a_time_nothing_changes(self):
		name = self.assignment()
		self.assertFalse(run("Adjust Shift Times", self.permission(name, arrival_time=None))["shift_times_adjusted"])
		self.assertEqual(self.hours(name), (at("08:00:00"), at("17:00:00")))


class TestCancel(ShiftPermissionScriptCase):
	def test_who_may_cancel_and_until_when(self):
		name = self.assignment()
		doc = self.permission(name, workflow_state="Approved")
		for user, roles, allowed in (
			(self.employee.user_id, [], True), (self.approver.user_id, [], True),
			("stranger@example.com", ["System Manager"], True), ("stranger@example.com", ["Employee"], False),
		):
			with self.set_user(user), patch("frappe.get_roles", return_value=roles):
				if allowed:
					self.assertTrue(run("Check Cancel Request", doc)["cancel_checked"])
				else:
					self.assertRaises(frappe.ValidationError, run, "Check Cancel Request", doc)
		with self.assertRaisesRegex(frappe.ValidationError, "past date"):
			run("Check Cancel Request", self.permission(name, workflow_state="Approved", date=self.yesterday))
		with self.assertRaisesRegex(frappe.ValidationError, "Only an approved"):
			run("Check Cancel Request", self.permission(name))

	def test_undo_resets_only_its_own_side(self):
		for shift_type, log_type, hours in (
			(DAY, "IN", (at("08:00:00"), at("15:00:00"))),
			(NIGHT, "OUT", (at("22:00:00"), at("05:00:00", self.tomorrow))),
		):
			changed = (at("10:00:00"), at("15:00:00")) if shift_type == DAY else (at("22:00:00"), at("02:00:00", self.tomorrow))
			name = self.assignment(shift_type, start_datetime=changed[0], end_datetime=changed[1])
			doc = self.permission(name, log_type)
			checkin = self.checkin(log_type, changed[0], shift_permission=doc.name)
			run("Undo Shift Times", doc)
			self.assertEqual(self.hours(name), hours)
			self.assertFalse(frappe.db.exists("Employee Checkin", checkin))


class TestMessages(ShiftPermissionScriptCase):
	def logs(self, doc):
		return frappe.get_all("Notification Log", {"document_type": DOCTYPE, "document_name": doc.name}, ["for_user", "subject", "email_content"])

	def assert_pushed(self, employee, title, doc):
		self.enqueue.assert_called_once()
		push = self.enqueue.call_args
		self.assertEqual(push.args[0], "one_fm.utils.send_push_notification")
		self.assertEqual((push.kwargs["employee_id"], push.kwargs["title"]), (employee, title))
		self.assertEqual(push.kwargs["data"], {"url": f"/app/shift-permission/{doc.name}"})
		self.enqueue.reset_mock()

	def test_the_approver_gets_a_push(self):
		doc = self.permission(self.assignment())
		run("Tell Approver", doc)
		self.assert_pushed(self.approver.name, "Shift Permission for approval", doc)

	def test_the_employee_hears_the_decision(self):
		name = self.assignment()
		for state, log_type, words in (
			("Approved", "IN", "has been Approved by"), ("Rejected", "IN", "marked absent"), ("Rejected", "OUT", "make sure to checkout"),
		):
			doc = self.permission(name, log_type, workflow_state=state)
			run("Tell Employee Decision", doc)
			self.assert_pushed(self.employee.name, f"Shift Permission {state}", doc)
			[log] = self.logs(doc)
			self.assertEqual(log.for_user, self.employee.user_id)
			self.assertIn(words, log.email_content)

	def test_the_owner_hears_of_a_return(self):
		doc = self.permission(self.assignment())
		run("Tell Owner Returned", doc)
		[log] = self.logs(doc)
		self.assertEqual(log.for_user, doc.owner)
		self.assertIn("returned to Draft", log.subject)


class TestRetireShiftPermissionWorkflow(FrappeTestCase):
	def test_workflow_and_rule_go_off_and_only_the_rules_todos_close(self):
		rule = retire_shift_permission_workflow.RULE
		todos = []
		for made_by in (rule, None):
			todo = frappe.get_doc({
				"doctype": "ToDo", "description": "test", "status": "Open", "reference_type": DOCTYPE,
				"reference_name": "_T-SP", "assignment_rule": made_by, "allocated_to": "Administrator",
			})
			todo.name = f"_T-{frappe.generate_hash(length=10)}"
			todo.db_insert()
			todos.append(todo.name)

		for _run in range(2):
			retire_shift_permission_workflow.execute()

		self.assertFalse(frappe.db.exists("Workflow", {"name": DOCTYPE, "is_active": 1}))
		self.assertFalse(frappe.db.exists("Assignment Rule", {"name": rule, "disabled": 0}))
		self.assertEqual([frappe.db.get_value("ToDo", name, "status") for name in todos], ["Closed", "Open"])
