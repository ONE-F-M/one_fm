# Copyright (c) 2027, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Attendance Request Lifecycle and Cancellation maps run as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe import _
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, now_datetime, today

from one_fm.overrides.attendance_request import AttendanceRequestOverride

DOCTYPE = "Attendance Request"
EMPLOYEE = "HR-EMP-TEST-1"
OWNER = "owner@example.com"
APPROVER = "approver@example.com"
PUSH = "one_fm.overrides.attendance_request.send_attendance_request_push"
MAIL = "one_fm.processor.sendemail"

SCRIPTS = {
	"Attendance Request - Notify Employee Approved": """# Email to the person who made the request and mobile push to the employee: the request was approved.
period = (frappe.utils.format_date(doc.from_date), frappe.utils.format_date(doc.to_date))
body = _("Your {0} request from {1} to {2} was approved.").format(_(doc.reason), *period)

frappe.enqueue(
    "one_fm.processor.sendemail",
    queue="short",
    enqueue_after_commit=True,
    recipients=[doc.owner],
    subject=_("Attendance Request - Approved"),
    message=_("Your Attendance Request {0} has been Approved").format(frappe.utils.get_link_to_form(doc.doctype, doc.name)),
    reference_doctype=doc.doctype,
    reference_name=doc.name,
)
frappe.enqueue(
    "one_fm.overrides.attendance_request.send_attendance_request_push",
    queue="short",
    enqueue_after_commit=True,
    employee=doc.employee,
    title=_("Attendance Request Approved"),
    body=body,
    attendance_request=doc.name,
)
result["notified_employee"] = doc.employee
""",
	"Attendance Request - Notify Employee Rejected": """# Email to the person who made the request and mobile push to the employee: the request was rejected.
period = (frappe.utils.format_date(doc.from_date), frappe.utils.format_date(doc.to_date))
body = _("Your {0} request from {1} to {2} was rejected.").format(_(doc.reason), *period)

frappe.enqueue(
    "one_fm.processor.sendemail",
    queue="short",
    enqueue_after_commit=True,
    recipients=[doc.owner],
    subject=_("Attendance Request - Rejected"),
    message=_("Your Attendance Request {0} has been Rejected").format(frappe.utils.get_link_to_form(doc.doctype, doc.name)),
    reference_doctype=doc.doctype,
    reference_name=doc.name,
)
frappe.enqueue(
    "one_fm.overrides.attendance_request.send_attendance_request_push",
    queue="short",
    enqueue_after_commit=True,
    employee=doc.employee,
    title=_("Attendance Request Rejected"),
    body=body,
    attendance_request=doc.name,
)
result["notified_employee"] = doc.employee
""",
	"Attendance Request Cancellation - Check Canceller": """# Only these roles may cancel an approved Attendance Request.
CANCEL_ROLES = {"System Manager"}

if frappe.session.user != "Administrator" and not CANCEL_ROLES & set(frappe.get_roles()):
    frappe.throw(_("Only {0} can cancel an approved Attendance Request.").format(", ".join(sorted(CANCEL_ROLES))))
""",
	"Block WFH Before Leave": """# Attendance Request rule: no Work From Home on the last working day before an approved Annual Leave.
from erpnext.setup.doctype.employee.employee import is_holiday

BLOCKED_REASON = "Work From Home"
LEAVE_TYPE = "Annual Leave"

if doc.reason == BLOCKED_REASON:
    next_date = frappe.utils.add_days(doc.to_date, 1)
    while is_holiday(doc.employee, next_date):
        next_date = frappe.utils.add_days(next_date, 1)
    leave = {
        "employee": doc.employee,
        "from_date": next_date,
        "leave_type": LEAVE_TYPE,
        "status": "Approved",
        "docstatus": 1,
    }
    if frappe.db.exists("Leave Application", leave):
        frappe.throw(
            _("You cannot select 'Work From Home' for {0} because your annual leave starts on {1}.").format(
                frappe.utils.format_date(doc.to_date), frappe.utils.format_date(next_date)
            )
        )
""",
	"Cancel Linked Attendance Records": """# Cancel the submitted Attendance this request marked. It runs before the request is cancelled, because a request
# with submitted Attendance linked to it cannot be cancelled.
linked = frappe.get_all("Attendance", filters={"attendance_request": doc.name, "docstatus": 1}, pluck="name")
for name in linked:
    frappe.get_doc("Attendance", name).cancel()

result["cancelled_attendance"] = linked
""",
	"Check Approver On Submit": """# Only the approver on the request may approve it. A Director's request may be approved by anyone the task lets act.
# The nightly attendance run sets ignore_supervisor_check before it approves what is still pending.
from one_fm.utils import has_super_user_role

user = frappe.session.user
employee_user = frappe.db.get_value("Employee", doc.employee, "user_id")
allowed = (
    frappe.flags.ignore_supervisor_check
    or user in (doc.approver_user, "Administrator")
    or (employee_user and has_super_user_role(employee_user))
)
if not allowed:
    frappe.throw(_("You are not the employee supervisor"))

# The step after this one needs the role. Naming it here tells the approver what to ask for.
APPROVER_ROLE = "Shift Supervisor"
if not frappe.flags.ignore_supervisor_check and user != "Administrator" and APPROVER_ROLE not in frappe.get_roles(user):
    frappe.throw(_("You need the role {0} to approve this request. Ask HR to add it.").format(APPROVER_ROLE))
""",
	"Mark Attendance For Dates": """# Mark attendance for each requested day up to today. The nightly attendance run marks the days still to come.
# Safe to run again: a day that already has the right status is left alone.
STATUS_FOR_REASON = {"On Duty": "Present"}
DEFAULT_STATUS = "Work From Home"
DEFAULT_HOURS = 8

status = STATUS_FOR_REASON.get(doc.reason, DEFAULT_STATUS)


def mark(day):
    shift = frappe.db.get_value(
        "Shift Assignment",
        {"employee": doc.employee, "docstatus": 1, "status": "Active", "start_date": day},
        ["shift", "shift_type", "roster_type", "project", "site", "operations_role"],
        as_dict=True,
        order_by="creation desc",
    ) or frappe._dict()
    hours = frappe.db.get_value("Shift Type", shift.shift_type, "duration") if shift else DEFAULT_HOURS
    link = {
        "status": status,
        "working_hours": hours,
        "attendance_request": doc.name,
        "reference_doctype": doc.doctype,
        "reference_docname": doc.name,
    }
    existing = frappe.db.get_value(
        "Attendance", {"employee": doc.employee, "attendance_date": day, "docstatus": ["!=", 2]}, "name",
        order_by="creation desc",
    )
    if existing:
        attendance = frappe.get_doc("Attendance", existing)
        old = attendance.status
        if old == status:
            return False
        attendance.db_set(link)
        attendance.add_comment(
            "Info",
            _("Changed the status from {0} to {1} via Attendance Request").format(frappe.bold(old), frappe.bold(status)),
        )
        return True
    attendance = frappe.get_doc({
        "doctype": "Attendance",
        "employee": doc.employee,
        "attendance_date": day,
        "shift": shift.shift_type,
        "operations_shift": shift.shift,
        "roster_type": shift.roster_type or "",
        "project": shift.project,
        "site": shift.site,
        "operations_role": shift.operations_role,
        **link,
    })
    attendance.insert(ignore_permissions=True)  # the approver has no create right on Attendance
    attendance.submit()
    return True


marked, failed = [], []
day, last = frappe.utils.getdate(doc.from_date), min(frappe.utils.getdate(doc.to_date), frappe.utils.getdate())
while day <= last:
    frappe.db.savepoint("mark_request_day")
    try:
        if mark(day):
            marked.append(str(day))
    except Exception as error:
        frappe.db.rollback(save_point="mark_request_day")
        frappe.log_error(title=f"Attendance Request {doc.name}: {day}", message=frappe.get_traceback())
        failed.append(f"{day}: {frappe.utils.strip_html(str(error))}")
    day = frappe.utils.add_days(day, 1)

if failed:
    # The approval stands. The comment tells HR which days to mark by hand.
    doc.add_comment("Comment", _("Attendance could not be marked for: {0}").format("<br>".join(failed)))

result["marked_dates"] = marked
result["failed_dates"] = failed
""",
	"Notify Approver Of Request": """# Email and mobile push to the approver: a request waits for a decision.
period = (frappe.utils.format_date(doc.from_date), frappe.utils.format_date(doc.to_date))
body = _("{0} submitted a {1} request from {2} to {3}.").format(doc.employee_name, _(doc.reason), *period)

frappe.enqueue(
    "one_fm.processor.sendemail",
    queue="short",
    enqueue_after_commit=True,
    recipients=[doc.approver_user],
    subject=_("Attendance Request {0} needs your approval").format(doc.name),
    message=body + "<br>" + frappe.utils.get_link_to_form(doc.doctype, doc.name),
    reference_doctype=doc.doctype,
    reference_name=doc.name,
)
frappe.enqueue(
    "one_fm.overrides.attendance_request.send_attendance_request_push",
    queue="short",
    enqueue_after_commit=True,
    employee=doc.approver,
    title=_("Attendance Request for approval"),
    body=body,
    attendance_request=doc.name,
)
result["notified_approver"] = doc.approver_user
""",
	"Reassign Request To Owner": """# Tell the person who made the request that it came back. The map then opens their Submit task again.
frappe.enqueue(
    "one_fm.processor.sendemail",
    queue="short",
    enqueue_after_commit=True,
    recipients=[doc.owner],
    subject=_("Attendance Request {0} returned to Draft").format(doc.name),
    message=_("Attendance Request: {0} has been returned to Draft. Please check and review.").format(
        frappe.utils.get_link_to_form(doc.doctype, doc.name)
    ),
    reference_doctype=doc.doctype,
    reference_name=doc.name,
)
result["returned_to"] = doc.owner
""",
	"Set Request Approver": """# Attendance Request rule: who approves. The Review task goes to approver_user.
# It runs again at each submit, so a changed line manager is picked up. A request under review keeps its approver.
from one_fm.utils import get_approver

if doc.workflow_state in (None, "", "Draft"):
    approver = get_approver(doc.employee)
    row = frappe.db.get_value("Employee", approver, ["employee_name", "user_id"], as_dict=True) if approver else None
    if not row or not row.user_id:
        frappe.throw(
            _("No approver with a user was found for {0}. Set Reports To on the employee record.").format(doc.employee)
        )
    if (doc.approver, doc.approver_user) != (approver, row.user_id):
        doc.db_set({"approver": approver, "approver_name": row.employee_name, "approver_user": row.user_id})

result["approver_user"] = doc.approver_user
# The gateway after this step reads request_stage: New, Submit for Review or Approve.
result["request_stage"] = task_data.get("action") or "New"
""",
	"Validate Half Day Date": """# Attendance Request rule: the half day lies inside the requested period.
if doc.half_day:
    getdate = frappe.utils.getdate
    if not doc.half_day_date:
        frappe.throw(_("Half day date is required"))
    if not getdate(doc.from_date) <= getdate(doc.half_day_date) <= getdate(doc.to_date):
        frappe.throw(_("Half day date should be in between from date and to date"))
""",
	"Validate Request Dates": """# Attendance Request rules: who may ask and for which dates. This step runs when the request is created, when it is
# submitted for review and when it is approved. A message here refuses that action.
# Past dates are measured from the day the request was created, so a returned or late approved request still passes.
from hrms.hr.utils import validate_active_employee

ALLOW_PAST_DATES = False

try:
    validate_active_employee(doc.employee)
except frappe.ValidationError as error:
    frappe.throw(str(error))  # only a plain message refuses the action; other error types stop the map

getdate = frappe.utils.getdate
from_date, to_date = getdate(doc.from_date), getdate(doc.to_date)
joining, relieving = frappe.db.get_value("Employee", doc.employee, ["date_of_joining", "relieving_date"])
title = _("Invalid From Date")
if from_date > to_date:
    frappe.throw(_("To date can not be less than from date"), title=title)
if joining and from_date < getdate(joining):
    frappe.throw(_("From date can not be less than employee's joining date"), title=title)
if relieving and to_date > getdate(relieving):
    frappe.throw(_("To date can not greater than employee's relieving date"), title=title)
if from_date < getdate(doc.creation) and not ALLOW_PAST_DATES:
    frappe.throw(_("Please note that Attendance Request cannot be created for a past date"), title=title)

if not task_data.get("action"):
    # New request: say when a requested day already has attendance. It does not stop the request.
    marked = frappe.get_all(
        "Attendance",
        filters={"employee": doc.employee, "attendance_date": ["between", [doc.from_date, doc.to_date]], "docstatus": ["!=", 2]},
        fields=["attendance_date", "status"],
        order_by="attendance_date",
        limit=1,
    )
    if marked:
        frappe.msgprint(
            _("Attendance for {0} is already marked as {1}.").format(
                frappe.utils.format_date(marked[0].attendance_date), marked[0].status
            )
        )
    result["attendance_already_marked"] = bool(marked)
""",
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"_": _,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": doc.doctype,
		"context_docname": doc.name,
	}
	exec(SCRIPTS[script_name], namespace)
	return result


def request(**values):
	doc = frappe._dict(
		doctype=DOCTYPE,
		name="AR-TEST-1",
		owner=OWNER,
		employee=EMPLOYEE,
		employee_name="Test Employee",
		reason="On Duty",
		from_date=today(),
		to_date=today(),
		creation=now_datetime(),
		half_day=0,
		half_day_date=None,
		workflow_state="Draft",
		approver="HR-EMP-TEST-2",
		approver_user=APPROVER,
		comments=[],
	)
	doc.update(values)
	doc.add_comment = lambda kind, text: doc.comments.append(text)
	doc.db_set = doc.update
	return doc


def db_values(**rows):
	"""frappe.db.get_value that answers the given doctypes (spaces as underscores) and reads the rest."""
	real = frappe.db.get_value

	def get_value(doctype, *args, **kwargs):
		key = doctype.replace(" ", "_")
		return rows[key] if key in rows else real(doctype, *args, **kwargs)

	return patch("frappe.db.get_value", side_effect=get_value)


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestValidateRequestDates(FrappeTestCase):
	NAME = "Validate Request Dates"

	def check(self, doc, joining=None, relieving=None, marked=(), **task_data):
		with (
			patch("hrms.hr.utils.validate_active_employee"),
			db_values(Employee=(joining, relieving)),
			patch("frappe.get_all", return_value=list(marked)),
		):
			return run(self.NAME, doc, **task_data)

	def assertRefused(self, text, doc, **kwargs):
		with self.assertRaisesRegex(frappe.ValidationError, text) as raised:
			self.check(doc, **kwargs)
		# Only the plain type refuses the action; a subclass stops the map.
		self.assertIs(type(raised.exception), frappe.ValidationError)

	def test_each_date_rule_refuses(self):
		self.assertRefused("less than from date", request(to_date=add_days(today(), -1)))
		self.assertRefused("joining date", request(), joining=add_days(today(), 1))
		self.assertRefused("relieving date", request(to_date=add_days(today(), 5)), relieving=add_days(today(), 1))
		self.assertRefused("past date", request(from_date=add_days(today(), -1)))

	def test_inactive_employee_is_refused_with_a_plain_error(self):
		class Inactive(frappe.ValidationError):
			pass

		with patch("hrms.hr.utils.validate_active_employee", side_effect=Inactive("Inactive Employee")):
			with self.assertRaisesRegex(frappe.ValidationError, "Inactive Employee") as raised:
				run(self.NAME, request())
		self.assertIs(type(raised.exception), frappe.ValidationError)

	def test_past_dates_count_from_the_creation_day(self):
		yesterday = add_days(today(), -1)
		self.check(request(from_date=yesterday, creation=yesterday), action="Approve")

	def test_marked_day_is_only_a_notice_on_a_new_request(self):
		marked = [frappe._dict(attendance_date=getdate(), status="Absent")]
		self.assertTrue(self.check(request(), marked=marked)["attendance_already_marked"])
		self.assertFalse(self.check(request())["attendance_already_marked"])
		self.assertNotIn(
			"attendance_already_marked", self.check(request(), marked=marked, action="Submit for Review")
		)


class TestValidateHalfDayDate(FrappeTestCase):
	def test_half_day_date(self):
		name = "Validate Half Day Date"
		run(name, request())
		run(name, request(half_day=1, half_day_date=today()))
		for day in (None, add_days(today(), 1), add_days(today(), -1)):
			with self.assertRaises(frappe.ValidationError):
				run(name, request(half_day=1, half_day_date=day))


class TestBlockWFHBeforeLeave(FrappeTestCase):
	def check(self, leave_exists=True, holidays=(), **values):
		with (
			patch(
				"erpnext.setup.doctype.employee.employee.is_holiday",
				side_effect=lambda employee, day: str(day) in holidays,
			),
			patch("frappe.db.exists", return_value=leave_exists) as exists,
		):
			run("Block WFH Before Leave", request(**values))
		return exists

	def test_leave_on_the_next_working_day_refuses_work_from_home(self):
		with self.assertRaisesRegex(frappe.ValidationError, "annual leave"):
			self.check(reason="Work From Home")

	def test_holidays_are_skipped(self):
		holidays = (str(add_days(today(), 1)), str(add_days(today(), 2)))
		exists = self.check(leave_exists=False, holidays=holidays, reason="Work From Home")
		self.assertEqual(str(exists.call_args.args[1]["from_date"]), str(add_days(today(), 3)))

	def test_on_duty_is_not_checked(self):
		self.check(reason="On Duty").assert_not_called()


class TestSetRequestApprover(FrappeTestCase):
	def set(self, doc, approver="HR-EMP-TEST-3", user="new@example.com", **task_data):
		row = frappe._dict(employee_name="New Approver", user_id=user)
		with patch("one_fm.utils.get_approver", return_value=approver), db_values(Employee=row):
			return run("Set Request Approver", doc, **task_data)

	def test_draft_gets_the_current_approver(self):
		doc = request()
		result = self.set(doc)
		self.assertEqual(
			(doc.approver, doc.approver_name, doc.approver_user), ("HR-EMP-TEST-3", "New Approver", "new@example.com")
		)
		self.assertEqual(result, {"approver_user": "new@example.com", "request_stage": "New"})

	def test_pending_request_keeps_its_approver(self):
		doc = request(workflow_state="Pending Approval")
		self.assertEqual(self.set(doc, action="Approve")["request_stage"], "Approve")
		self.assertEqual(doc.approver_user, APPROVER)

	def test_no_approver_with_a_user_is_refused(self):
		for kwargs in ({"approver": None}, {"user": None}):
			with self.assertRaisesRegex(frappe.ValidationError, "No approver"):
				self.set(request(), **kwargs)


class TestCheckApproverOnSubmit(FrappeTestCase):
	def check(self, user, roles=("Shift Supervisor",), director=False):
		with (
			patch.dict(frappe.session, {"user": user}),
			patch("frappe.get_roles", return_value=list(roles)),
			patch("one_fm.utils.has_super_user_role", return_value=director),
			db_values(Employee=OWNER),
		):
			run("Check Approver On Submit", request())

	def test_who_may_approve(self):
		self.check(APPROVER)
		self.check("Administrator", roles=())
		self.check("someone@example.com", director=True)
		with self.assertRaisesRegex(frappe.ValidationError, "not the employee supervisor"):
			self.check("someone@example.com")
		with self.assertRaisesRegex(frappe.ValidationError, "Shift Supervisor"):
			self.check(APPROVER, roles=("Employee",))

	def test_nightly_run_is_not_checked(self):
		frappe.flags.ignore_supervisor_check = True
		self.addCleanup(frappe.flags.pop, "ignore_supervisor_check", None)
		self.check("someone@example.com", roles=())


class FakeAttendance(frappe._dict):
	def insert(self, ignore_permissions=False):
		self.inserted = ignore_permissions

	def submit(self):
		if self.fails:
			raise frappe.ValidationError("day fails")
		self.docstatus = 1

	def cancel(self):
		self.docstatus = 2

	def db_set(self, values):
		self.update(values)

	def add_comment(self, kind, text):
		self.comment = text


class TestMarkAttendanceForDates(FrappeTestCase):
	def mark(self, doc, existing=None, shift=None, fails_on=None):
		"""Returns (result, new rows). existing is the row every day already has."""
		rows = []

		def get_doc(*args):
			if args[0] == "Attendance":
				return existing
			row = FakeAttendance(args[0])
			row.fails = str(row.attendance_date) == str(fails_on)
			rows.append(row)
			return row

		values = {"Shift_Assignment": shift, "Attendance": existing and existing.name, "Shift_Type": 9}
		with patch("frappe.get_doc", side_effect=get_doc), patch("frappe.log_error"), db_values(**values):
			return run("Mark Attendance For Dates", doc), rows

	def test_new_row_up_to_today(self):
		result, rows = self.mark(request(from_date=add_days(today(), -1), to_date=add_days(today(), 3)))
		self.assertEqual(result["marked_dates"], [str(add_days(today(), -1)), today()])
		row = rows[-1]
		self.assertEqual(
			(row.status, row.working_hours, row.docstatus, row.inserted, row.attendance_request, row.reference_docname),
			("Present", 8, 1, True, "AR-TEST-1", "AR-TEST-1"),
		)

	def test_shift_details_come_from_the_assignment(self):
		shift = frappe._dict(
			shift="Shift A", shift_type="Day", roster_type="Basic", project="P", site="S", operations_role="R"
		)
		_result, rows = self.mark(request(reason="Work From Home"), shift=shift)
		row = rows[0]
		self.assertEqual(
			(row.status, row.working_hours, row.operations_shift, row.shift, row.roster_type, row.project, row.site),
			("Work From Home", 9, "Shift A", "Day", "Basic", "P", "S"),
		)

	def test_existing_row_is_changed_once(self):
		existing = FakeAttendance(name="ATT-TEST-1", status="Absent", docstatus=1)
		result, rows = self.mark(request(), existing=existing)
		self.assertEqual((rows, result["marked_dates"]), ([], [today()]))
		self.assertEqual((existing.status, existing.attendance_request), ("Present", "AR-TEST-1"))
		self.assertIn("Attendance Request", existing.comment)

		result, rows = self.mark(request(), existing=existing)
		self.assertEqual((rows, result["marked_dates"]), ([], []))

	def test_failed_day_does_not_stop_the_others(self):
		yesterday = add_days(today(), -1)
		doc = request(from_date=yesterday)
		result, _rows = self.mark(doc, fails_on=yesterday)
		self.assertEqual(result["marked_dates"], [today()])
		self.assertEqual(result["failed_dates"], [f"{yesterday}: day fails"])
		self.assertIn(str(yesterday), doc.comments[0])


class TestNotifications(FrappeTestCase):
	def send(self, script_name):
		with patch("frappe.enqueue") as enqueue:
			run(script_name, request())
		jobs = {call.args[0]: call.kwargs for call in enqueue.call_args_list}
		self.assertTrue(all(job["enqueue_after_commit"] for job in jobs.values()))
		return jobs

	def test_approver_is_told(self):
		jobs = self.send("Notify Approver Of Request")
		self.assertEqual(jobs[MAIL]["recipients"], [APPROVER])
		self.assertEqual(jobs[PUSH]["employee"], "HR-EMP-TEST-2")

	def test_employee_is_told_the_decision(self):
		for decision in ("Approved", "Rejected"):
			jobs = self.send(f"Attendance Request - Notify Employee {decision}")
			self.assertEqual(jobs[MAIL]["recipients"], [OWNER])
			self.assertIn(decision, jobs[MAIL]["message"])
			self.assertEqual(jobs[PUSH]["employee"], EMPLOYEE)
			self.assertIn(decision.lower(), jobs[PUSH]["body"])

	def test_owner_is_told_when_it_comes_back(self):
		jobs = self.send("Reassign Request To Owner")
		self.assertEqual(list(jobs), [MAIL])
		self.assertEqual(jobs[MAIL]["recipients"], [OWNER])


class TestCancellation(FrappeTestCase):
	def test_only_a_system_manager_cancels(self):
		name = "Attendance Request Cancellation - Check Canceller"
		with patch.dict(frappe.session, {"user": APPROVER}):
			with patch("frappe.get_roles", return_value=["System Manager"]):
				run(name, request())
			with patch("frappe.get_roles", return_value=["HR Manager"]):
				with self.assertRaisesRegex(frappe.ValidationError, "System Manager"):
					run(name, request())

	def test_submitted_rows_of_the_request_are_cancelled(self):
		rows = {"ATT-1": FakeAttendance(docstatus=1), "ATT-2": FakeAttendance(docstatus=1)}
		with (
			patch("frappe.get_all", return_value=list(rows)) as get_all,
			patch("frappe.get_doc", side_effect=lambda doctype, name: rows[name]),
		):
			result = run("Cancel Linked Attendance Records", request())
		self.assertEqual(get_all.call_args.kwargs["filters"], {"attendance_request": "AR-TEST-1", "docstatus": 1})
		self.assertEqual([row.docstatus for row in rows.values()], [2, 2])
		self.assertEqual(result["cancelled_attendance"], list(rows))


class TestControllerLeavesAttendanceToTheMap(FrappeTestCase):
	def test_hrms_methods_do_not_run(self):
		# HRMS validates, marks and cancels in these methods; each would read or write Attendance.
		doc = AttendanceRequestOverride(
			{"doctype": DOCTYPE, "name": "AR-TEST-1", "employee": EMPLOYEE, "from_date": today(), "to_date": today()}
		)
		with (
			patch("frappe.get_all") as get_all,
			patch("frappe.get_doc") as get_doc,
			patch("frappe.new_doc") as new_doc,
			patch("hrms.hr.doctype.attendance_request.attendance_request.validate_active_employee") as active,
		):
			doc.validate()
			doc.on_submit()
			doc.on_cancel()
		for call in (get_all, get_doc, new_doc, active):
			call.assert_not_called()
