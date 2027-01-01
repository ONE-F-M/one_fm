# Copyright (c) 2027, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Shift Request Lifecycle process runs as script tasks, its APIs and its retire patch.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate

from one_fm.api.v1 import shift_request as api
from one_fm.patches.v15_0 import retire_shift_request_workflow

DOCTYPE = "Shift Request"
DAY, NIGHT = "_Test Shift Request Day", "_Test Shift Request Night"

SCRIPTS = {
	"Apply Approved Shift Request": '''# Put the approved Shift Request on the roster: the Employee Schedules of its days and the Shift Assignment of today.
# Safe to run again. Shift Assignments of later days are made by the daily roster job.
import datetime

getdate = frappe.utils.getdate
today = getdate()
first_day = getdate(doc.from_date)
last_day = getdate(doc.to_date or doc.from_date)
days = [first_day + datetime.timedelta(days=n) for n in range((last_day - first_day).days + 1)]
in_range = ["between", [first_day, last_day]]
approved_shift_types = {getdate(row.date): row.shift_type for row in doc.get("custom_shift_preview") or []}
shift_worker = frappe.db.get_value("Employee", doc.employee, "shift_working")
project = frappe.db.get_value("Operations Shift", doc.operations_shift, "project")
post_abbrv = frappe.db.get_value("Operations Role", doc.operations_role, "post_abbrv")


def shift_on(day):
    """The Shift Type the approver saw for the day, with its start and end."""
    shift_type = approved_shift_types.get(day) or doc.shift_type
    start_time, end_time = frappe.db.get_value("Shift Type", shift_type, ["start_time", "end_time"])
    midnight = datetime.datetime.combine(day, datetime.time())
    return {
        "shift_type": shift_type,
        "start_datetime": midnight + start_time,
        "end_datetime": midnight + end_time + datetime.timedelta(days=1 if end_time < start_time else 0),
    }


def put_on_shift(day, schedule=None, day_off_ot=0):
    """Write the requested shift on the day's Employee Schedule, or add the schedule."""
    values = {
        "shift": doc.operations_shift,
        "operations_role": doc.operations_role,
        "employee_availability": "Working",
        "roster_type": doc.roster_type,
        "department": doc.department,
        "site": doc.site,
        "project": project,
        "reference_doctype": doc.doctype,
        "reference_docname": doc.name,
        **shift_on(day),
    }
    if day_off_ot:
        values["day_off_ot"] = 1
    if schedule:
        frappe.db.set_value("Employee Schedule", schedule, {**values, "post_abbrv": post_abbrv})
    else:
        new_schedule = frappe.new_doc("Employee Schedule")
        new_schedule.update({**values, "employee": doc.employee, "date": day})
        new_schedule.insert(ignore_permissions=True)


def roster_every_day():
    """Working and day off schedules take the requested shift; days without one get a new schedule."""
    if not shift_worker:
        return
    for day in days:
        open_day = {"employee": doc.employee, "date": day}
        schedule = frappe.db.get_value(
            "Employee Schedule", {**open_day, "roster_type": doc.roster_type, "employee_availability": ["in", ["Working", "Day Off", "Client Day Off"]]},
            order_by="creation desc",
        ) or frappe.db.get_value("Employee Schedule", {**open_day, "employee_availability": ["in", ["Day Off", "Client Day Off"]]}, order_by="creation desc")
        put_on_shift(day, schedule)


def assignment_on(employee, day):
    return frappe.db.get_value("Shift Assignment", {"employee": employee, "start_date": day, "roster_type": "Basic", "docstatus": 1}, order_by="creation desc")


def assignment_values(day, day_off_ot=0):
    values = {
        "company": doc.company,
        "shift": doc.operations_shift,
        "roster_type": doc.roster_type,
        "site": doc.site,
        "project": project,
        "site_location": doc.check_in_site,
        "check_in_site": doc.check_in_site,
        "check_out_site": doc.check_out_site,
        "shift_request": doc.name,
        **shift_on(day),
    }
    if doc.operations_role:
        values["operations_role"] = doc.operations_role
    if day_off_ot:
        values["custom_day_off_ot"] = 1
    return values


def change_assignment(name, day, day_off_ot=0):
    frappe.db.set_value("Shift Assignment", name, assignment_values(day, day_off_ot))


def create_assignment(day, day_off_ot=0):
    made_before = frappe.db.get_value("Shift Assignment", {"employee": doc.employee, "shift_request": doc.name, "start_date": day, "docstatus": 1}, order_by="creation desc")
    if made_before:
        return made_before
    assignment = frappe.new_doc("Shift Assignment")
    assignment.update({**assignment_values(day, day_off_ot), "employee": doc.employee, "start_date": day})
    # A Day Off Overtime shift may start on a later day, which the Shift Assignment checks refuse.
    assignment.flags.ignore_validate = bool(day_off_ot)
    assignment.insert(ignore_permissions=True)
    assignment.submit()
    return assignment.name


def give_day_off():
    client = doc.purpose == "Assign Client Day Off"
    basic_only = {} if client else {"roster_type": "Basic"}
    for assignment in frappe.get_all(
        "Shift Assignment", {"employee": doc.employee, "start_date": in_range, "docstatus": ["<", 2], **basic_only}, ["name", "start_date"]
    ):
        if assignment.start_date == first_day or assignment.start_date >= today:
            frappe.db.delete("Employee Checkin", {"employee": doc.employee, "shift_assignment": assignment.name})
        if assignment.start_date >= today:
            frappe.db.delete("Shift Assignment", {"name": assignment.name})

    schedules = {}
    for row in frappe.get_all("Employee Schedule", {"employee": doc.employee, "date": in_range}, ["name", "date", "roster_type"]):
        if row.roster_type != "Over-Time":
            schedules[row.date] = row.name
        elif client:
            frappe.delete_doc("Employee Schedule", row.name, ignore_permissions=True)

    employee_project = frappe.db.get_value("Employee", doc.employee, "project")
    for day in days:
        if day in schedules:
            schedule = frappe.get_doc("Employee Schedule", schedules[day])
        else:
            schedule = frappe.new_doc("Employee Schedule")
            schedule.update({"employee": doc.employee, "date": day, "roster_type": "Basic"})
        schedule.update({
            "employee_availability": "Client Day Off" if client else "Day Off",
            "reference_doctype": doc.doctype,
            "reference_docname": doc.name,
        })
        if employee_project:
            schedule.project = employee_project
        schedule.save(ignore_permissions=True)


def assign_unrostered():
    roster_every_day()
    if today in days:
        create_assignment(today)


def update_existing():
    assignment = assignment_on(doc.employee, today)
    if doc.roster_type == "Basic" and today in days and assignment:
        change_assignment(assignment, today)
    roster_every_day()


def replace_existing():
    if doc.roster_type != "Basic":
        return
    if today in days:
        replaced = assignment_on(doc.replaced_employee, today)
        if not replaced:
            frappe.throw(_("Employee being replaced has no Shift Assignment today."))
        assignment = assignment_on(doc.employee, today)
        if assignment:
            change_assignment(assignment, today)
        else:
            assignment = create_assignment(today)
        frappe.db.set_value("Shift Assignment", replaced, {"is_replaced": 1, "replaced_shift_assignment": assignment})
        frappe.db.set_value("Employee Checkin", {"shift_assignment": replaced}, "is_replaced", 1)
    if shift_worker:
        for row in frappe.get_all("Employee Schedule", {"employee": doc.employee, "date": in_range, "roster_type": "Basic"}, ["name", "date"]):
            put_on_shift(row.date, row.name)
            replaced_schedule = frappe.db.get_value("Employee Schedule", {"employee": doc.replaced_employee, "date": row.date}, order_by="creation desc")
            if replaced_schedule:
                frappe.db.set_value("Employee Schedule", replaced_schedule, {"is_replaced": 1, "replaced_employee_schedule": row.name})


def day_off_overtime():
    for row in frappe.get_all("Employee Schedule", {"employee": doc.employee, "date": in_range, "roster_type": doc.roster_type}, ["name", "date"]):
        put_on_shift(row.date, row.name, day_off_ot=1)
    assignment = assignment_on(doc.employee, first_day)
    if assignment:
        change_assignment(assignment, first_day, day_off_ot=1)
    else:
        create_assignment(first_day, day_off_ot=1)


steps = {
    "Assign Day Off": give_day_off,
    "Assign Client Day Off": give_day_off,
    "Assign Unrostered Employee": assign_unrostered,
    "Update Existing Assignment": update_existing,
    "Replace Existing Assignment": replace_existing,
    "Day Off Overtime": day_off_overtime,
}
try:
    steps[doc.purpose]()
except frappe.PermissionError:
    raise
except frappe.ValidationError as error:
    # Plain throw: the approval is refused with this reason and nothing is kept.
    frappe.throw(str(error))

frappe.db.set_value("Shift Request", doc.name, "status", "Approved")
result["shift_assignments_applied"] = True
''',
	"Check Shift Request Canceller": '''# Refuse the cancel request unless a System Manager or an Attendance Manager asked for it.
MAY_CANCEL = {"System Manager", "Attendance Manager"}

if frappe.session.user != "Administrator" and not MAY_CANCEL & set(frappe.get_roles()):
    frappe.throw(_("Only a System Manager or an Attendance Manager can cancel an approved Shift Request."))

result["canceller_checked"] = True
''',
	"Check Shift Request": '''# Refuse the step, with the reason, when the Shift Request breaks a purpose, date, roster or overlap rule.
# Runs when the request is created, sent for review and decided. A refusal on creation stops the save.
import datetime

getdate = frappe.utils.getdate
action = task_data.get("action")
user = frappe.session.user
first_day = getdate(doc.from_date)
last_day = getdate(doc.to_date or doc.from_date)
days = [first_day + datetime.timedelta(days=n) for n in range((last_day - first_day).days + 1)]
PAST_DATE_PURPOSES = ("Assign Day Off", "Assign Client Day Off")


def check_decider():
    """A Projects Manager decides only on their own projects. The map already limits everyone else."""
    roles = frappe.get_roles(user)
    if user in (doc.approver, doc.custom_reports_to_user, doc.custom_project_manager_user):
        return
    if "Projects Manager" in roles and not {"Attendance Manager", "System Manager"} & set(roles):
        frappe.throw(_("Only the approver, the manager of this project or an Attendance Manager can decide on this Shift Request."))


def has_basic_assignment(employee):
    return frappe.db.exists(
        "Shift Assignment",
        {"employee": employee, "start_date": ["between", [first_day, last_day]], "roster_type": "Basic", "docstatus": ["<", 2]},
    )


def check_purpose():
    if doc.purpose == "Assign Unrostered Employee":
        in_range = ["between", [first_day, last_day]]
        rostered = frappe.get_all(
            "Employee Schedule", {"employee": doc.employee, "employee_availability": "Working", "date": in_range}, pluck="date"
        )
        assignments = frappe.get_all(
            "Shift Assignment", {"employee": doc.employee, "docstatus": 1, "start_date": in_range}, ["start_date", "shift_request"]
        )
        # After a failed step and Retry, this request may already have made its own assignments.
        assigned = {row.start_date for row in assignments if row.shift_request != doc.name}
        if set(rostered) & assigned:
            frappe.throw(_("Employee is already assigned to a shift within this date range."))
    elif doc.purpose == "Replace Existing Assignment":
        if not doc.replaced_employee:
            frappe.throw(_("Select the employee being replaced."))
        if not has_basic_assignment(doc.replaced_employee):
            frappe.throw(_("Employee being replaced does not have existing shift."))
    elif doc.purpose == "Update Existing Assignment":
        if not has_basic_assignment(doc.employee):
            frappe.throw(_("Employee does not have an existing assignment. Even employees with day off do not have an existing assignment. If you want to assign a shift to an employee with a day off please use Assign Unrostered Employee."))
    elif doc.purpose == "Day Off Overtime" and action == "Approve":
        schedules = frappe.get_all(
            "Employee Schedule",
            {"employee": doc.employee, "date": ["between", [first_day, last_day]]},
            ["date", "employee_availability", "day_off_ot", "reference_docname"],
        )
        # After a failed step and Retry, this request may already have turned the Day Off into overtime.
        days_off = {
            row.date for row in schedules
            if row.employee_availability == "Day Off" or (row.day_off_ot and row.reference_docname == doc.name)
        }
        missing = [str(day) for day in days if day not in days_off]
        if missing:
            frappe.throw(_("Day Off Overtime needs a Day Off on every day of the request. {0} has no Day Off on {1}.").format(doc.employee_name, frappe.bold(", ".join(missing))))


def check_past_date():
    if first_day >= getdate() or doc.purpose in PAST_DATE_PURPOSES:
        return
    attendance_manager = frappe.db.get_single_value("ONEFM General Setting", "attendance_manager")
    if user == "Administrator" or user == frappe.db.get_value("Employee", attendance_manager, "user_id"):
        return
    frappe.throw(
        _("Please note that Shift Requests cannot be updated to a past date.") if action else _("Please note that Shift Requests cannot be created for a past date."),
        title=_("Invalid Start Date"),
    )


def check_overtime_overlap():
    """An Over-Time request may not overlap the employee's Basic shift on the first day."""
    if doc.roster_type != "Over-Time" or not doc.shift_type:
        return
    start_time, end_time = frappe.db.get_value("Shift Type", doc.shift_type, ["start_time", "end_time"])
    midnight = datetime.datetime.combine(first_day, datetime.time())
    overtime_start = midnight + start_time
    overtime_end = midnight + end_time + datetime.timedelta(days=1 if end_time < start_time else 0)
    basic_shifts = frappe.get_all(
        "Shift Assignment",
        {"employee": doc.employee, "start_date": first_day, "roster_type": "Basic", "status": "Active", "docstatus": 1},
        ["shift", "start_datetime", "end_datetime"],
    )
    for basic in basic_shifts:
        if basic.start_datetime and basic.end_datetime and overtime_start < basic.end_datetime and overtime_end > basic.start_datetime:
            frappe.throw(
                _("Employee {0} already has a Basic Shift {1} that overlaps within this period.").format(frappe.bold(doc.employee), frappe.bold(basic.shift)),
                title=_("Overlapping Shifts"),
            )


def shift_preview():
    """One row per day, only when a day of the range has its own timing on the Operations Shift."""
    if not doc.operations_shift:
        return []
    operations_shift = frappe.get_doc("Operations Shift", doc.operations_shift)
    if not operations_shift.shift_timing_override_required:
        return []
    own_timing = {row.day_of_week: row.shift_type for row in operations_shift.operations_shift_timing or []}
    if not any(day.strftime("%A") in own_timing for day in days):
        return []
    return [
        {"date": day, "day": day.strftime("%A"), "shift_type": own_timing.get(day.strftime("%A"), operations_shift.shift_type)}
        for day in days
    ]


if action in ("Approve", "Reject", "Return To Draft"):
    check_decider()

# A request that broke a rule while it waited can still be rejected or returned.
if action not in ("Reject", "Return To Draft"):
    check_purpose()
    check_past_date()
    if action != "Approve":
        check_overtime_overlap()
    if action and doc.docstatus == 0:  # after a failed step and Retry the request is already submitted
        doc.status = "Draft"
        doc.to_date = last_day
        if action == "Submit for Review":
            doc.set("custom_shift_preview", shift_preview())
        try:
            doc.save()
        except frappe.PermissionError:
            raise
        except frappe.ValidationError as error:
            # Plain throw: the engine shows it as a form check; a subclass would halt the process.
            frappe.throw(str(error))

result["shift_request_checked"] = True
''',
	"Release Shift Assignments Of Cancelled Shift Request": '''# Cancel and delete the Shift Assignments of the cancelled Shift Request, then give the employee back today's rostered shift.
getdate = frappe.utils.getdate
today = getdate()


def release():
    for name in frappe.get_all("Shift Assignment", {"employee": doc.employee, "shift_request": doc.name}, pluck="name"):
        assignment = frappe.get_doc("Shift Assignment", name)
        assignment.flags.ignore_permissions = True
        if assignment.docstatus == 1:
            assignment.cancel()
        assignment.delete(ignore_permissions=True)


def restore_today():
    if not getdate(doc.from_date) <= today <= getdate(doc.to_date or doc.from_date):
        return
    schedule = frappe.db.get_value(
        "Employee Schedule",
        {"employee": doc.employee, "date": today, "employee_availability": "Working"},
        ["employee", "employee_name", "department", "operations_role", "shift", "site", "project", "shift_type", "roster_type"],
        as_dict=True,
        order_by="creation desc",
    )
    if not schedule or frappe.db.exists(
        "Shift Assignment", {"employee": doc.employee, "start_date": today, "roster_type": schedule.roster_type, "docstatus": 1}
    ):
        return
    assignment = frappe.get_doc({"doctype": "Shift Assignment", "start_date": today, **schedule})
    assignment.insert(ignore_permissions=True)
    assignment.submit()


try:
    release()
    restore_today()
except frappe.PermissionError:
    raise
except frappe.ValidationError as error:
    # Plain throw: the cancel is refused with this reason, for example a check-in linked to the Shift Assignment.
    frappe.throw(str(error))

result["shift_assignments_released"] = True
''',
	"Shift Request - Mark Past Day Off Attendance": '''# Mark Day Off attendance for the days of an approved Assign Day Off request that have already passed.
# A day with submitted payroll or with an Attendance Check is left alone. An error is logged and never blocks the approval.
import datetime

getdate = frappe.utils.getdate


def settled_elsewhere(day):
    return frappe.db.exists(
        "Salary Slip", {"employee": doc.employee, "start_date": ["<=", day], "end_date": [">=", day], "docstatus": 1}
    ) or frappe.db.exists("Attendance Check", {"employee": doc.employee, "date": day, "roster_type": "Basic", "docstatus": ["<", 2]})


def mark_day_off(day):
    comment = _("Day Off from Shift Request {0}").format(doc.name)
    attendance = frappe.db.get_value(
        "Attendance",
        {"employee": doc.employee, "attendance_date": day, "roster_type": "Basic", "docstatus": ["<", 2]},
        ["name", "status", "docstatus"],
        as_dict=True,
        order_by="creation desc",
    )
    if attendance:
        if attendance.status == "Absent" and attendance.docstatus == 1:
            frappe.db.set_value("Attendance", attendance.name, {"status": "Day Off", "working_hours": 0, "day_off_ot": 0, "comment": comment})
            frappe.get_doc("Attendance", attendance.name).add_comment(
                "Comment", _("Status changed from Absent to Day Off by the approved Shift Request {0}.").format(doc.name)
            )
        return
    employee = frappe.db.get_value("Employee", doc.employee, ["employee_name", "company", "department"], as_dict=True)
    new_attendance = frappe.get_doc({
        "doctype": "Attendance",
        "employee": doc.employee,
        "attendance_date": day,
        "status": "Day Off",
        "roster_type": "Basic",
        "working_hours": 0,
        "shift_assignment": frappe.db.get_value(
            "Shift Assignment", {"employee": doc.employee, "start_date": day, "roster_type": "Basic", "docstatus": 1},
            order_by="creation desc",
        ),
        "comment": comment,
        **employee,
    })
    new_attendance.insert(ignore_permissions=True)
    new_attendance.submit()
    # The Attendance record copies the overtime mark from the schedule; a Day Off is never overtime.
    frappe.db.set_value("Attendance", new_attendance.name, "day_off_ot", 0)


day = getdate(doc.from_date)
marked = 0
while doc.purpose == "Assign Day Off" and day <= getdate(doc.to_date or doc.from_date) and day < getdate():
    frappe.db.savepoint("past_day_off")
    try:
        if not settled_elsewhere(day):
            mark_day_off(day)
            marked += 1
    except Exception:
        frappe.db.rollback(save_point="past_day_off")
        frappe.log_error(title=_("Day Off attendance not marked for Shift Request {0}").format(doc.name), message=frappe.get_traceback())
    day += datetime.timedelta(days=1)

result["past_days_checked"] = marked
''',
	"Tell Employee Shift Request Decision": '''# Email the employee and leave a mobile notification saying the Shift Request was approved or rejected.
employee_user = frappe.db.get_value("Employee", doc.employee, "user_id")
if employee_user:
    frappe.enqueue(
        "one_fm.processor.sendemail",
        queue="short",
        enqueue_after_commit=True,
        recipients=[employee_user],
        subject=f"{doc.doctype} - {doc.workflow_state}",
        message=_("Your {0} {1} has been {2}").format(doc.doctype, doc.name, doc.workflow_state),
        reference_doctype=doc.doctype,
        reference_name=doc.name,
    )
    decision = _("approved") if doc.workflow_state == "Approved" else _("rejected")
    frappe.get_doc({
        "doctype": "Notification Log",
        "type": "Alert",
        "one_fm_mobile_app": 1,
        "subject": _("Shift Request {0}").format(decision),
        "email_content": _("Your shift request for {0} was {1}.").format(frappe.utils.formatdate(doc.from_date, "d MMM"), decision),
        "for_user": employee_user,
        "from_user": frappe.session.user,
        "document_type": doc.doctype,
        "document_name": doc.name,
    }).insert(ignore_permissions=True)

result["employee_notified"] = bool(employee_user)
''',
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	exec(
		SCRIPTS[script_name],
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


def make_shift_types():
	for name, start, end in ((DAY, "08:00:00", "17:00:00"), (NIGHT, "20:00:00", "05:00:00")):
		if not frappe.db.exists("Shift Type", name):
			row = frappe.new_doc("Shift Type")
			row.update({"start_time": start, "end_time": end})
			row.name = name
			row.db_insert()


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class ShiftRequestScriptCase(FrappeTestCase):
	"""Two shift workers with an empty roster around today. Each test starts from the same rows."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.today, cls.tomorrow, cls.yesterday = getdate(), add_days(getdate(), 1), add_days(getdate(), -1)
		rows = frappe.get_all(
			"Employee",
			{
				"status": "Active", "shift_working": 1, "user_id": ["is", "set"], "shift": ["is", "set"],
				"relieving_date": ["is", "not set"],
			},
			["name", "employee_name", "user_id", "company", "department", "site", "project", "shift"],
			order_by="name",
			limit=2,
		)
		if len(rows) < 2:
			raise unittest.SkipTest("Needs two active shift workers with a user")
		cls.employee, cls.other = rows
		make_shift_types()
		for row in rows:
			frappe.db.set_value("Operations Shift", row.shift, {"shift_type": DAY, "shift_timing_override_required": 0})
			frappe.clear_document_cache("Operations Shift", row.shift)
			cls.addClassCleanup(frappe.clear_document_cache, "Operations Shift", row.shift)
		employee = ["in", [row.name for row in rows]]
		start, end = add_days(cls.today, -6), add_days(cls.today, 6)
		for doctype, field in (
			("Employee Schedule", "date"), ("Shift Assignment", "start_date"), ("Attendance", "attendance_date"), ("Attendance Check", "date"),
		):
			frappe.db.delete(doctype, {"employee": employee, field: ["between", [start, end]]})
		frappe.db.delete("Salary Slip", {"employee": employee, "end_date": [">=", start]})
		frappe.db.delete("Employee Checkin", {"employee": employee, "time": [">=", start]})

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("shift_request_test")
		self.addCleanup(frappe.db.rollback, save_point="shift_request_test")

	def insert_row(self, doctype, **values):
		"""A row written straight to the table, without controllers or processes."""
		doc = frappe.new_doc(doctype)
		doc.update(values)
		doc.name = f"_T-{frappe.generate_hash(length=10)}"
		doc.db_insert()
		return frappe.get_doc(doctype, doc.name)

	def request(self, purpose, start=None, end=None, **values):
		e = self.employee
		start = start or self.today
		return self.insert_row(DOCTYPE, **{
			"employee": e.name, "employee_name": e.employee_name, "company": e.company, "department": e.department,
			"purpose": purpose, "from_date": start, "to_date": end or start, "operations_shift": e.shift,
			"operations_role": frappe.db.get_value("Operations Role", {"shift": e.shift}) or frappe.db.get_value("Operations Role", {}),
			"shift_type": DAY, "site": e.site, "project": e.project, "roster_type": "Basic", "approver": "approver@example.com",
			"workflow_state": "Draft", "status": "Draft", **values,
		})

	def assignment(self, employee=None, day=None, roster_type="Basic", **values):
		e, day = employee or self.employee, day or self.today
		return self.insert_row("Shift Assignment", **{
			"employee": e.name, "company": e.company, "start_date": day, "shift": e.shift, "shift_type": DAY,
			"roster_type": roster_type, "status": "Active", "docstatus": 1,
			"start_datetime": f"{day} 08:00:00", "end_datetime": f"{day} 17:00:00", **values,
		}).name

	def schedule(self, employee=None, day=None, availability="Working", roster_type="Basic"):
		e = employee or self.employee
		return self.insert_row(
			"Employee Schedule", employee=e.name, date=day or self.today, employee_availability=availability, roster_type=roster_type,
		).name

	def rostered(self, day=None, employee=None):
		return frappe.db.get_value(
			"Employee Schedule", {"employee": (employee or self.employee).name, "date": day or self.today, "roster_type": "Basic"},
			["employee_availability", "shift_type", "day_off_ot", "is_replaced", "reference_docname"], as_dict=True,
		) or frappe._dict()

	def made_by(self, doc):
		return frappe.get_all("Shift Assignment", {"shift_request": doc.name, "docstatus": 1}, ["start_date", "custom_day_off_ot"])


class TestCheckShiftRequest(ShiftRequestScriptCase):
	def check(self, doc, action=None, user="Administrator"):
		doc.save = lambda: None
		with self.set_user(user):
			return run("Check Shift Request", doc, **({"action": action} if action else {}))

	def assert_refused(self, words, doc, action=None, user="Administrator"):
		with self.assertRaisesRegex(frappe.ValidationError, words):
			self.check(doc, action, user)

	def test_unrostered_employee_may_not_be_assigned_already(self):
		doc = self.request("Assign Unrostered Employee")
		self.schedule()
		self.assertTrue(self.check(doc)["shift_request_checked"])
		self.assignment()
		self.assert_refused("already assigned", doc)

	def test_a_check_deletes_no_schedule(self):
		name = self.schedule()
		self.check(self.request("Assign Unrostered Employee"))
		self.assertTrue(frappe.db.exists("Employee Schedule", name))

	def test_replace_needs_an_employee_with_a_shift(self):
		self.assert_refused("Select the employee", self.request("Replace Existing Assignment"))
		doc = self.request("Replace Existing Assignment", replaced_employee=self.other.name)
		self.assert_refused("does not have existing shift", doc)
		self.assignment(self.other)
		self.check(doc)

	def test_update_needs_an_assignment(self):
		doc = self.request("Update Existing Assignment")
		self.assert_refused("does not have an existing assignment", doc)
		self.assignment()
		self.check(doc)

	def test_day_off_overtime_needs_a_day_off_on_every_day_at_approval(self):
		doc = self.request("Day Off Overtime", end=self.tomorrow)
		self.schedule(availability="Day Off")
		self.check(doc)
		self.assert_refused("needs a Day Off on every day", doc, "Approve")
		self.schedule(day=self.tomorrow, availability="Day Off")
		self.check(doc, "Approve")

	def test_a_past_date_is_for_a_day_off_or_the_attendance_manager(self):
		user = self.employee.user_id
		doc = self.request("Assign Unrostered Employee", self.yesterday)
		frappe.db.set_single_value("ONEFM General Setting", "attendance_manager", self.other.name)
		self.assert_refused("created for a past date", doc, user=user)
		self.assert_refused("updated to a past date", doc, "Submit for Review", user)
		self.check(doc, user=self.other.user_id)
		self.check(self.request("Assign Day Off", self.yesterday), user=user)

	def test_a_request_whose_date_passed_can_be_rejected_or_returned(self):
		doc = self.request("Assign Unrostered Employee", self.yesterday, approver=self.employee.user_id)
		for action in ("Reject", "Return To Draft"):
			self.check(doc, action, self.employee.user_id)

	def test_overtime_may_not_overlap_the_basic_shift(self):
		self.assignment()
		self.assert_refused("overlaps", self.request("Update Existing Assignment", roster_type="Over-Time"))
		self.check(self.request("Update Existing Assignment", roster_type="Over-Time", shift_type=NIGHT))

	def test_a_projects_manager_decides_only_on_own_projects(self):
		doc = self.request("Assign Day Off")
		user = self.employee.user_id
		with patch("frappe.get_roles", return_value=["Projects Manager"]):
			self.assert_refused("Only the approver", doc, "Approve", user)
			doc.custom_project_manager_user = user
			self.check(doc, "Approve", user)


class TestApplyApprovedShiftRequest(ShiftRequestScriptCase):
	def apply(self, purpose, start=None, end=None, **values):
		doc = self.request(purpose, start, end, docstatus=1, workflow_state="Approved", **values)
		self.assertTrue(run("Apply Approved Shift Request", doc)["shift_assignments_applied"])
		self.assertEqual(frappe.db.get_value(DOCTYPE, doc.name, "status"), "Approved")
		return doc

	def test_unrostered_employee_is_rostered_each_day_and_assigned_today_once(self):
		self.schedule(availability="Day Off")
		doc = self.apply("Assign Unrostered Employee", end=self.tomorrow)
		for day in (self.today, self.tomorrow):
			self.assertEqual(self.rostered(day).employee_availability, "Working")
			self.assertEqual(self.rostered(day).reference_docname, doc.name)
		run("Apply Approved Shift Request", doc)
		self.assertEqual([row.start_date for row in self.made_by(doc)], [self.today])

	def test_update_changes_the_assignment_and_the_schedule(self):
		name = self.assignment()
		self.schedule()
		doc = self.apply("Update Existing Assignment", shift_type=NIGHT)
		row = frappe.db.get_value("Shift Assignment", name, ["shift_type", "shift_request", "end_datetime"], as_dict=True)
		self.assertEqual((row.shift_type, row.shift_request, row.end_datetime.date()), (NIGHT, doc.name, self.tomorrow))
		self.assertEqual(self.rostered().shift_type, NIGHT)

	def test_replace_marks_the_other_employee_replaced(self):
		theirs = self.assignment(self.other)
		self.schedule()
		self.schedule(self.other)
		doc = self.apply("Replace Existing Assignment", replaced_employee=self.other.name)
		self.assertEqual(len(self.made_by(doc)), 1)
		self.assertTrue(frappe.db.get_value("Shift Assignment", theirs, "is_replaced"))
		self.assertTrue(self.rostered(employee=self.other).is_replaced)

	def test_day_off_covers_every_day_and_keeps_the_past_assignment(self):
		past, now = self.assignment(day=self.yesterday), self.assignment()
		self.schedule()
		overtime = self.schedule(roster_type="Over-Time")
		self.apply("Assign Day Off", self.yesterday, self.tomorrow)
		for day in (self.yesterday, self.today, self.tomorrow):
			self.assertEqual(self.rostered(day).employee_availability, "Day Off")
		self.assertTrue(frappe.db.exists("Shift Assignment", past))
		self.assertFalse(frappe.db.exists("Shift Assignment", now))
		self.assertTrue(frappe.db.exists("Employee Schedule", overtime))

	def test_client_day_off_removes_the_overtime_schedule(self):
		self.schedule()
		overtime = self.schedule(roster_type="Over-Time")
		self.apply("Assign Client Day Off")
		self.assertEqual(self.rostered().employee_availability, "Client Day Off")
		self.assertFalse(frappe.db.exists("Employee Schedule", overtime))

	def test_day_off_overtime_marks_the_schedule_and_the_assignment(self):
		self.schedule(availability="Day Off")
		doc = self.apply("Day Off Overtime")
		self.assertEqual((self.rostered().employee_availability, self.rostered().day_off_ot), ("Working", 1))
		self.assertEqual([row.custom_day_off_ot for row in self.made_by(doc)], [1])


class TestPastDayOffAttendance(ShiftRequestScriptCase):
	def status(self, day):
		return frappe.db.get_value("Attendance", {"employee": self.employee.name, "attendance_date": day, "docstatus": 1}, "status")

	def test_only_past_days_become_day_off(self):
		run("Shift Request - Mark Past Day Off Attendance", self.request("Assign Day Off", self.yesterday, self.today))
		self.assertEqual(self.status(self.yesterday), "Day Off")
		self.assertIsNone(self.status(self.today))

	def test_absent_becomes_day_off_unless_an_attendance_check_settles_the_day(self):
		self.insert_row(
			"Attendance", employee=self.employee.name, attendance_date=self.yesterday, status="Absent", roster_type="Basic", docstatus=1,
		)
		doc = self.request("Assign Day Off", self.yesterday)
		check = self.insert_row("Attendance Check", employee=self.employee.name, date=self.yesterday, roster_type="Basic")
		run("Shift Request - Mark Past Day Off Attendance", doc)
		self.assertEqual(self.status(self.yesterday), "Absent")
		frappe.db.delete("Attendance Check", {"name": check.name})
		run("Shift Request - Mark Past Day Off Attendance", doc)
		self.assertEqual(self.status(self.yesterday), "Day Off")


class TestCancelScripts(ShiftRequestScriptCase):
	def test_only_a_system_or_attendance_manager_may_cancel(self):
		doc = self.request("Assign Unrostered Employee")
		with self.set_user(self.employee.user_id):
			with patch("frappe.get_roles", return_value=["Employee"]), self.assertRaises(frappe.ValidationError):
				run("Check Shift Request Canceller", doc)
			for role in ("Attendance Manager", "System Manager"):
				with patch("frappe.get_roles", return_value=[role]):
					self.assertTrue(run("Check Shift Request Canceller", doc)["canceller_checked"])

	def test_release_deletes_only_the_assignments_of_the_request(self):
		doc = self.request("Assign Unrostered Employee", end=self.tomorrow)
		mine = self.assignment(shift_request=doc.name)
		other = self.assignment(day=self.tomorrow)
		run("Release Shift Assignments Of Cancelled Shift Request", doc)
		self.assertFalse(frappe.db.exists("Shift Assignment", mine))
		self.assertTrue(frappe.db.exists("Shift Assignment", other))


class TestTellEmployeeDecision(ShiftRequestScriptCase):
	def tell(self, state):
		doc = self.request("Assign Day Off", workflow_state=state)
		with patch("frappe.enqueue") as enqueue:
			told = run("Tell Employee Shift Request Decision", doc)["employee_notified"]
		logs = frappe.get_all(
			"Notification Log", {"document_type": DOCTYPE, "document_name": doc.name}, ["subject", "for_user", "one_fm_mobile_app"]
		)
		return told, enqueue, logs

	def test_the_employee_gets_one_email_and_one_mobile_notification(self):
		for state, subject in (("Approved", "Shift Request approved"), ("Rejected", "Shift Request rejected")):
			_told, enqueue, logs = self.tell(state)
			self.assertEqual(enqueue.call_args.kwargs["recipients"], [self.employee.user_id])
			self.assertEqual(logs, [{"subject": subject, "for_user": self.employee.user_id, "one_fm_mobile_app": 1}])

	def test_an_employee_without_a_user_is_skipped(self):
		frappe.db.set_value("Employee", self.employee.name, "user_id", None)
		told, enqueue, logs = self.tell("Approved")
		self.assertFalse(told)
		enqueue.assert_not_called()
		self.assertEqual(logs, [])


class TestShiftRequestApi(ShiftRequestScriptCase):
	"""The mobile APIs complete the waiting task and keep nothing the map refused."""

	def call(self, method, *args, task=None, refuse=None):
		frappe.local.response = frappe._dict()
		with patch.object(api, "get_waiting_task", return_value=task) as waiting, \
				patch.object(api, "complete_waiting_task", side_effect=refuse) as complete, \
				patch.object(api, "check_own_employee", return_value=True), \
				patch.object(frappe.db, "commit"), patch.object(frappe.db, "rollback") as rollback:
			method(*args)
		return frappe.local.response, waiting, complete, rollback

	def act(self, **kwargs):
		doc = self.request("Assign Day Off", workflow_state="Pending Approval")
		return doc, self.call(api.shift_request_action, doc.name, "Approve", **kwargs)

	def test_action_completes_the_waiting_task(self):
		task = {"instance_name": "I", "task_id": "T"}
		doc, (result, waiting, complete, rollback) = self.act(task=task)
		waiting.assert_called_once_with(DOCTYPE, doc.name, "Approve")
		complete.assert_called_once_with(task, "Approve")
		rollback.assert_not_called()
		self.assertEqual((result["status_code"], result["data"]["name"]), (200, doc.name))

	def test_a_refused_action_is_rolled_back_with_its_reason(self):
		_doc, (result, _waiting, _complete, rollback) = self.act(task={"task_id": "T"}, refuse=frappe.ValidationError("No Day Off"))
		rollback.assert_called_once_with()
		self.assertEqual((result["status_code"], result["error"]), (500, "No Day Off"))

	def test_an_action_without_a_waiting_task_is_refused(self):
		_doc, (result, _waiting, complete, rollback) = self.act()
		complete.assert_not_called()
		rollback.assert_called_once_with()
		self.assertEqual(result["status_code"], 500)

	def test_another_user_is_refused(self):
		doc = self.request("Assign Day Off", workflow_state="Pending Approval")
		with self.set_user(self.employee.user_id):
			result, _waiting, complete, _rollback = self.call(api.shift_request_action, doc.name, "Approve", task={"task_id": "T"})
		complete.assert_not_called()
		self.assertEqual(result["status_code"], 403)

	def test_create_submits_for_review_or_rolls_back(self):
		employee_id = frappe.db.get_value("Employee", self.employee.name, "employee_id")
		args = (api.create_shift_request, employee_id, "Assign Day Off", str(self.today), str(self.today))
		with patch.object(api.frappe.model.document.Document, "insert", lambda doc, **kwargs: doc.db_insert()), \
				patch.object(api.frappe.model.document.Document, "reload"):
			result, waiting, complete, rollback = self.call(*args, task={"task_id": "T"})
			self.assertEqual((waiting.call_args.args[2], result["status_code"]), ("Submit for Review", 201))
			complete.assert_called_once()
			rollback.assert_not_called()
			result, _waiting, _complete, rollback = self.call(*args)
			rollback.assert_called_once_with()
			self.assertEqual(result["status_code"], 500)


class TestRetireShiftRequestWorkflow(FrappeTestCase):
	def test_workflow_and_rules_go_off_their_todos_close_and_managers_may_cancel(self):
		rule = frappe.db.get_value("Assignment Rule", {"document_type": DOCTYPE})
		if not rule:
			self.skipTest("No Assignment Rule for Shift Request on this site")
		todos = []
		for made_by in (rule, None):
			todo = frappe.get_doc({
				"doctype": "ToDo", "description": "test", "status": "Open", "reference_type": DOCTYPE,
				"reference_name": "_T-SR", "assignment_rule": made_by, "allocated_to": "Administrator",
			})
			todo.name = f"_T-{frappe.generate_hash(length=10)}"
			todo.db_insert()
			todos.append(todo.name)

		for _run in range(2):
			retire_shift_request_workflow.execute()

		self.assertFalse(frappe.db.exists("Workflow", {"document_type": DOCTYPE, "is_active": 1}))
		self.assertFalse(frappe.db.exists("Assignment Rule", {"document_type": DOCTYPE, "disabled": 0}))
		self.assertEqual([frappe.db.get_value("ToDo", name, "status") for name in todos], ["Closed", "Open"])
		for role in ("Attendance Manager", "System Manager"):
			if frappe.db.exists("Role", role):
				rows = frappe.get_all("Custom DocPerm", {"parent": DOCTYPE, "role": role, "permlevel": 0}, ["read", "cancel"])
				self.assertEqual(rows, [{"read": 1, "cancel": 1}])
