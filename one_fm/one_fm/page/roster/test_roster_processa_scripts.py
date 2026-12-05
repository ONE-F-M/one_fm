# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""The Server Scripts of the Employee Schedule Generator, Approval, DSOT Digest and DSOT
Expiry maps.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one. Each test runs a script the way the engine does.
"""

from datetime import timedelta
from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, get_first_day, getdate, today

from one_fm.operations.doctype.operations_shift.operations_shift import resolve_shift_timing

SCRIPTS = {
	"Employee Schedule - Assign DSOT Approver": r'''# The DSOT Approver named in Operation Settings decides the request. When none is named,
# the Operation Manager named there decides it; with neither, any Operation Admin.
settings = frappe.db.get_value(
	"Operation Settings", "Operation Settings",
	["dsot_approver", "default_operation_manager"], as_dict=True,
) or frappe._dict()

approver = settings.get("dsot_approver") or settings.get("default_operation_manager")
if approver:
	result["assigned_user"] = approver
else:
	result["assigned_role"] = "Operation Admin"
''',
	"Employee Schedule - Assign Suspension Approver": r'''# A suspension request waits for any Operations Manager.
result["assigned_role"] = "Operations Manager"
''',
	"Employee Schedule - Create DSOT Shift Assignment": r'''# An approved double shift for today gets its Over-Time Shift Assignment now.
# Future dates need nothing: the 5-minute overtime_shift_assignment job picks up the
# Active row on its day. Safe to rerun: an existing Over-Time assignment is kept.
from one_fm.api.tasks import create_overtime_shift_assignment

today = frappe.utils.getdate()
result["dsot_shift_assignment"] = ""

if doc.employee_availability == "Working" and frappe.utils.getdate(doc.date) == today:
	existing = frappe.db.exists("Shift Assignment", {
		"employee": doc.employee,
		"start_date": doc.date,
		"roster_type": "Over-Time",
		"docstatus": 1,
	})
	if not existing:
		# The builder reads checkin_location, which Employee Schedule lacks: a _dict answers None.
		schedule = frappe._dict(doc.as_dict())
		schedule.doctype = doc.doctype
		try:
			create_overtime_shift_assignment(schedule, doc.date)
		except Exception:
			# The approval stands; the 5-minute job retries the assignment.
			frappe.log_error(
				title="Could not create the Shift Assignment for an approved DSOT",
				message=frappe.get_traceback(),
			)
		existing = frappe.db.exists("Shift Assignment", {
			"employee": doc.employee,
			"start_date": doc.date,
			"roster_type": "Over-Time",
			"docstatus": 1,
		})
	result["dsot_shift_assignment"] = existing or ""
''',
	"Employee Schedule - Hold Double Shifts": r'''# Rule: an Over-Time schedule is a double shift, and waits for DSOT approval, when the employee
# also has a Basic Working schedule on the same date.
# A row already decided is left alone, except a Rejected one: the roster rewrites a refused day
# under the same name, so that is a new request.
# One dsot_request per employee per roster run: the outcome email waits for every row in it.
# one_fm set_dsot_state calls is_double_shift through processa_rules.site_rules for ORM inserts.
from processa.processa_engine.instances.starting import start_process

OVERTIME = "Over-Time"
BASIC = "Basic"
WORKING = "Working"
REJECTED = "Rejected"
PENDING_DSOT = "Pending DSOT Approval"
APPROVAL_MODEL = "Employee Schedule Approval - v1"


def is_double_shift(employee, date, name=None):
	return bool(frappe.db.exists("Employee Schedule", {
		"employee": employee, "date": date, "roster_type": BASIC,
		"employee_availability": WORKING, "name": ["!=", name or ""],
	}))


def double_shift_rows(names):
	names = [name for name in (names or []) if name]
	if not names:
		return []
	candidates = frappe.get_all("Employee Schedule", filters={
		"name": ["in", names], "roster_type": OVERTIME, "employee_availability": WORKING,
		"workflow_state": ["in", [None, "", REJECTED]],
	}, fields=["name", "employee", "date", "employee_name"])
	if not candidates:
		return []
	working_that_day = {
		(row.employee, row.date)
		for row in frappe.get_all("Employee Schedule", filters={
			"employee": ["in", list({c.employee for c in candidates})],
			"date": ["in", list({c.date for c in candidates})],
			"roster_type": BASIC, "employee_availability": WORKING,
		}, fields=["employee", "date"])
	}
	return [c for c in candidates if (c.employee, c.date) in working_that_day]


def hold(names):
	pending = double_shift_rows(names)
	requests = {}
	for row in pending:
		request = requests.setdefault(row.employee, frappe.generate_hash(length=12))
		frappe.db.set_value("Employee Schedule", row.name,
			{"workflow_state": PENDING_DSOT, "dsot_request": request}, update_modified=False)
		# A Rejected row re-requested may still have a waiting instance from an older request.
		if not frappe.db.exists("BPMN Process Instance", {
			"process_model": APPROVAL_MODEL, "context_doctype": "Employee Schedule",
			"context_docname": row.name, "status": ["in", ["Queued", "Active"]],
		}):
			start_process(APPROVAL_MODEL, "Employee Schedule", row.name)
	if pending:
		details = "<br>".join(f"{row.employee_name} on {row.date}" for row in pending)
		frappe.msgprint(
			_("Notice: The requested Double Shift Overtime (DSOT) is currently Pending Approval. "
			"It is shown on the Roster UI in the Pending colour until it has been approved or rejected by the authorized user.")
			+ "<br><br>" + details,
			title=_("DSOT Pending Approval"), indicator="orange",
		)
	return [row.name for row in pending]


if bpmn_id:
	try:
		result["held_names"] = hold(task_data.get("overtime_names") or [])
	except frappe.ValidationError as e:
		frappe.throw(str(e))
	except Exception as e:
		frappe.log_error(title="Employee Schedule - Hold Double Shifts", message=frappe.get_traceback())
		frappe.throw(str(e))
''',
	"Employee Schedule - Notify DSOT Approver": r'''# A request for today's shift is emailed to the approver at once ("Urgent").
# Every other date waits for the 00:05 digest (Employee Schedule DSOT Digest map).
from one_fm.operations.doctype.employee_schedule.dsot_notification import send_urgent_email

approver = frappe.db.get_single_value("Operation Settings", "dsot_approver")
result["urgent_email_sent"] = False

if approver and frappe.utils.getdate(doc.date) == frappe.utils.getdate(frappe.utils.today()):
	try:
		row = frappe._dict({
			"name": doc.name,
			"employee": doc.employee,
			"employee_name": doc.employee_name,
			"date": doc.date,
			"shift": doc.shift,
			"shift_type": doc.shift_type,
			"start_datetime": doc.start_datetime,
			"end_datetime": doc.end_datetime,
		})
		send_urgent_email(approver, doc.employee, doc.employee_name or doc.employee, [row])
		result["urgent_email_sent"] = True
	except Exception:
		# The request stands without the email; the digest lists it tomorrow if still open.
		frappe.log_error(title="DSOT urgent notification", message=frappe.get_traceback())
''',
	"Employee Schedule - Reject Expired DSOT Requests": r'''# Hourly: a DSOT request nobody answered before its shift ended is rejected, because the
# hours are gone. The shift end is end_datetime (already rolled past midnight for night
# shifts); a row with no end_datetime is judged on its date. The rejection completes the
# row's DSOT Decision task with Reject, so the map sets Rejected and sends the outcome.
from processa.api.instances import complete_task

PENDING_DSOT = "Pending DSOT Approval"

now = frappe.utils.now_datetime()
expired = frappe.get_all(
	"Employee Schedule",
	filters=[
		["workflow_state", "=", PENDING_DSOT],
		["end_datetime", "is", "set"],
		["end_datetime", "<", now],
	],
	pluck="name",
)
expired += frappe.get_all(
	"Employee Schedule",
	filters=[
		["workflow_state", "=", PENDING_DSOT],
		["end_datetime", "is", "not set"],
		["date", "<", frappe.utils.today()],
	],
	pluck="name",
)

rejected, failed = [], []
for name in expired:
	tasks = frappe.get_all(
		"BPMN Active Task",
		filters={
			"parenttype": "BPMN Process Instance",
			"status": "Waiting",
			"task_name": "DSOT Decision",
			"target_doctype": "Employee Schedule",
			"target_docname": name,
		},
		fields=["parent", "task_id"],
		limit=1,
	)
	if not tasks:
		# No running instance (Processa Legacy Migration not run yet): left for the next hour.
		failed.append(name)
		continue
	try:
		complete_task(tasks[0].parent, tasks[0].task_id, frappe.as_json({"action": "Reject"}))
		rejected.append(name)
	except Exception:
		# One stuck request must not stop the rest being closed.
		failed.append(name)
		frappe.log_error(title=f"Could not reject the expired DSOT request {name}", message=frappe.get_traceback())

result["expired_rejected"] = rejected
result["expired_failed"] = failed
''',
	"Employee Schedule - Remove Over-Time on Suspension": r'''# A suspended day has no overtime: delete the employee's Over-Time schedules on that date.
# Runs after Set Suspended (the controller sets Employee Availability = Suspended and refuses
# past dates). Safe to rerun.
ot_rows = frappe.get_all(
	"Employee Schedule",
	filters={"employee": doc.employee, "date": doc.date, "roster_type": "Over-Time"},
	pluck="name",
)
if ot_rows:
	frappe.db.delete("Employee Schedule", {"name": ["in", ot_rows]})
result["removed_overtime_schedules"] = ot_rows
''',
	"Employee Schedule - Send DSOT Digest": r'''# 00:05 daily: ONE email to the DSOT Approver listing every pending overtime request that
# was not raised for its own day (those were emailed at once). Repeats daily until decided.
# The bulk Approve All / Reject All links sign the cutoff, so later rows are never swept in.
from one_fm.operations.doctype.employee_schedule.dsot_notification import (
	pending_overtime_rows,
	render_approval_request,
)
from one_fm.processor import sendemail

approver = frappe.db.get_single_value("Operation Settings", "dsot_approver")
result["digest_rows"] = 0

if approver:
	cutoff = str(frappe.utils.now_datetime())
	rows = pending_overtime_rows(cutoff)
	result["digest_rows"] = len(rows)
	if rows:
		try:
			subject = frappe._("DSOT Approval Request: {0} Pending Overtime Requests").format(len(rows))
			intro = frappe._("{0} overtime requests are waiting for your decision.").format(len(rows))
			message = render_approval_request(approver, rows, intro, digest_cutoff=cutoff)
			sendemail(
				recipients=[approver],
				subject=subject,
				content=message,
				reference_doctype="Employee Schedule",
				reference_name=rows[0].name,
				is_scheduler_email=True,
			)
		except Exception:
			frappe.log_error(title="DSOT daily digest", message=frappe.get_traceback())
''',
	"Employee Schedule - Send DSOT Outcome": r'''# The requestor gets one outcome email per request (rows sharing dsot_request), sent when
# the last pending row of that request is decided. A row with no dsot_request is a request of one.
from one_fm.operations.doctype.employee_schedule.dsot_notification import send_outcome_email

PENDING_DSOT = "Pending DSOT Approval"
DECIDED = ("Active", "Rejected")

field, value = ("dsot_request", doc.dsot_request) if doc.dsot_request else ("name", doc.name)
rows = frappe.get_all(
	"Employee Schedule",
	filters={field: value},
	fields=["name", "employee", "employee_name", "date", "site", "owner", "workflow_state", "modified_by"],
)

result["dsot_outcome_sent"] = False
if not any(row.workflow_state == PENDING_DSOT for row in rows):
	decided = [row for row in rows if row.workflow_state in DECIDED]
	if decided:
		try:
			send_outcome_email(requestor=decided[0].owner, employee=decided[0].employee, decided=decided)
			result["dsot_outcome_sent"] = True
		except Exception:
			frappe.log_error(title="DSOT outcome notification", message=frappe.get_traceback())
''',
	"Roster - Assign Annual Leave Reliever": r'''# Roster page "Assign Annual Leave Reliever": the reliever covers the on-leave employee's post
# for every day of the range.
# Ported from roster.py validate_al_relief (staging 829a13bfd, lines 2627-2676) and
# assign_annual_leave_reliever (2766-2840). The role and roster-permission checks stay in the
# endpoint; one_fm get_al_relief_context calls check_al_relief through processa_rules.site_rules.
# Rules kept:
# - Future dates only, from not after to.
# - The leave must be approved, belong to the employee and cover the range (found when not given).
# - The employee record must name project, site, shift and operations role (the covered post).
# - The reliever is another active shift-working employee.
# - Reliever Over-Time in the range (not Rejected) stops the request until confirmed (result
#   overtime_conflict); confirmed, it is deleted.
# - Each day's Basic row of the reliever is created or updated as annual leave relief.
getdate = frappe.utils.getdate
cint = frappe.utils.cint
cstr = frappe.utils.cstr


def check_al_relief(employee, from_date, to_date, leave_application=None):
	from_date, to_date = getdate(from_date), getdate(to_date)
	if from_date > to_date:
		frappe.throw(_("From Date cannot be after To Date."))
	if from_date <= getdate(frappe.utils.today()):
		frappe.throw(_("Annual leave relief can only be assigned for future dates."))
	if not leave_application:
		leave_application = frappe.db.get_value("Leave Application", {
			"employee": employee, "docstatus": 1, "status": "Approved",
			"from_date": ["<=", from_date], "to_date": [">=", to_date],
		}, "name")
		if not leave_application:
			frappe.throw(_("{0} has no approved leave application covering {1} to {2}.").format(employee, from_date, to_date))
	leave = frappe.db.get_value("Leave Application", leave_application,
		["name", "employee", "leave_type", "docstatus", "status", "from_date", "to_date"], as_dict=True)
	if not leave or leave.employee != employee:
		frappe.throw(_("Leave Application {0} does not belong to {1}.").format(leave_application, employee))
	if leave.docstatus != 1 or leave.status != "Approved":
		frappe.throw(_("Leave Application {0} is not approved.").format(leave_application))
	if not (getdate(leave.from_date) <= from_date and to_date <= getdate(leave.to_date)):
		frappe.throw(_("Leave Application {0} does not cover {1} to {2}.").format(leave_application, from_date, to_date))
	post = frappe.db.get_value("Employee", employee,
		["employee_name", "project", "site", "shift", "custom_operations_role_allocation"], as_dict=True)
	missing = [label for fieldname, label in (
		("project", _("Project")), ("site", _("Site")), ("shift", _("Shift")),
		("custom_operations_role_allocation", _("Operations Role")),
	) if not post.get(fieldname)]
	if missing:
		frappe.throw(_("{0} has no {1} on the Employee record, so the covered post is unknown.").format(employee, ", ".join(missing)))
	return leave, post


def assign():
	employee, reliever = task_data.get("employee"), task_data.get("reliever")
	leave, post = check_al_relief(employee, task_data.get("from_date"), task_data.get("to_date"), task_data.get("leave_application"))
	from_date, to_date = getdate(task_data.get("from_date")), getdate(task_data.get("to_date"))
	if reliever == employee:
		frappe.throw(_("An employee cannot be assigned as their own reliever."))
	if not frappe.db.exists("Employee", {"name": reliever, "status": "Active", "shift_working": 1}):
		frappe.throw(_("Reliever {0} must be an active shift-working employee.").format(reliever))

	overtime = frappe.get_all("Employee Schedule", filters={
		"employee": reliever, "roster_type": "Over-Time",
		"date": ["between", [from_date, to_date]], "workflow_state": ["!=", "Rejected"],
	}, fields=["name", "date"], order_by="date asc")
	if overtime and not cint(task_data.get("cancel_overtime")):
		# Nothing is written; the endpoint raises AnnualLeaveReliefOvertimeError with this message.
		result["overtime_conflict"] = _("{0} has overtime on {1}. Confirm to cancel it and assign the relief.").format(
			reliever, ", ".join(cstr(row.date) for row in overtime))
		return
	if overtime:
		frappe.db.delete("Employee Schedule", {"name": ["in", [row.name for row in overtime]]})

	shift_type = frappe.db.get_value("Operations Shift", post.shift, "shift_type")
	post_abbrv = frappe.db.get_value("Operations Role", post.custom_operations_role_allocation, "post_abbrv")
	schedules = []
	for i in range(frappe.utils.date_diff(to_date, from_date) + 1):
		day = frappe.utils.add_days(from_date, i)
		existing = frappe.db.get_value("Employee Schedule", {"employee": reliever, "date": day, "roster_type": "Basic"}, "name")
		schedule = frappe.get_doc("Employee Schedule", existing) if existing else frappe.new_doc("Employee Schedule")
		schedule.update({
			"employee": reliever, "date": day, "roster_type": "Basic", "employee_availability": "Working",
			"project": post.project, "site": post.site, "shift": post.shift, "shift_type": shift_type,
			"operations_role": post.custom_operations_role_allocation, "post_abbrv": post_abbrv,
			"is_annual_leave_reliever": 1, "leave_application": leave.name,
			"is_day_off_reliever": 0, "is_weekend_reliever": 0,
			"is_relieving_schedule": 0, "relieving_employee_schedule": None,
		})
		schedule.save()
		schedules.append(schedule.name)
	result["al_relief"] = {"schedules": schedules, "deleted_overtime": [row.name for row in overtime]}


if bpmn_id:
	try:
		assign()
	except frappe.ValidationError as e:
		frappe.throw(str(e))
	except Exception as e:
		frappe.log_error(title="Roster - Assign Annual Leave Reliever", message=frappe.get_traceback())
		frappe.throw(str(e))
''',
	"Roster - Check Schedule Overtime": r'''# Roster page "Change Employee Schedule (OT)": Over-Time for the selected cells.
# Ported from roster.py schedule_overtime (staging 829a13bfd, lines 510-537).
# Rule: the project end date option takes the end date from the project's contract,
# which must have one.
import json

cint = frappe.utils.cint

try:
	employees = task_data.get("employees") or []
	if isinstance(employees, str):
		employees = json.loads(employees)
	if not employees:
		frappe.throw(_("Employees must be selected."))
	shift = task_data.get("shift")
	end_date = task_data.get("end_date")
	if cint(task_data.get("project_end_date")) and not end_date:
		project = frappe.db.get_value("Operations Shift", shift, "project")
		if frappe.db.exists("Contracts", {"project": project}):
			contract, contract_end = frappe.db.get_value("Contracts", {"project": project}, ["name", "end_date"])
			if not contract_end:
				frappe.throw(_("Please set contract end date for contract: {0}").format(contract))
			end_date = str(contract_end)
	result["working_batches"] = [{
		"employees": employees,
		"shift": shift,
		"operations_role": task_data.get("operations_role"),
		"otRoster": "true",
		"start_date": task_data.get("start_date"),
		"end_date": end_date,
		"keep_days_off": 0,
		"day_off_ot": 0,
		"employee_list": list({obj["employee"] for obj in employees}),
	}]
except frappe.ValidationError as e:
	frappe.throw(str(e))
except Exception as e:
	frappe.log_error(title="Roster - Check Schedule Overtime", message=frappe.get_traceback())
	frappe.throw(str(e))
''',
	"Roster - Check Schedule Staff": r'''# Roster page "Change Employee Schedule" (Basic, or OT when otRoster is "true").
# Checks the request and expands it into one batch for "Roster - Write Working Schedules".
# A refused request throws: the Roster page shows the message and nothing is written.
# Ported from roster.py schedule_staff (staging 829a13bfd, lines 541-760).
import json
from datetime import timedelta

getdate = frappe.utils.getdate
cint = frappe.utils.cint
date_diff = frappe.utils.date_diff
get_first_day = frappe.utils.get_first_day
get_last_day = frappe.utils.get_last_day


def days_between(start, end):
	start, end = getdate(start), getdate(end)
	return [start + timedelta(days=i) for i in range(date_diff(end, start) + 1)]


def leave_dates(employees, start_date):
	"""Dates each employee is on leave from start_date: On Leave attendance and approved Annual Leave."""
	out = {}
	for row in frappe.get_all(
		"Attendance",
		{"attendance_date": [">=", start_date], "employee": ["in", employees], "docstatus": 1, "status": "On Leave"},
		["attendance_date", "employee"],
	):
		out.setdefault(row.employee, []).append(row.attendance_date)
	for leave in frappe.get_all(
		"Leave Application",
		{"employee": ["in", employees], "from_date": [">=", start_date], "leave_type": "Annual Leave", "status": "Approved"},
		["employee", "from_date", "to_date"],
	):
		days = days_between(leave.from_date, leave.to_date)
		out[leave.employee] = sorted(set(out.get(leave.employee, []) + days))
	return out


try:
	employees = task_data.get("employees") or []
	if isinstance(employees, str):
		employees = json.loads(employees)
	shift = task_data.get("shift")
	operations_role = task_data.get("operations_role")
	otRoster = task_data.get("otRoster")
	start_date = task_data.get("start_date")
	end_date = task_data.get("end_date")
	project_end_date = cint(task_data.get("project_end_date"))
	keep_days_off = cint(task_data.get("keep_days_off"))
	keep_days_off_ot = cint(task_data.get("keep_days_off_ot"))
	day_off_ot = cint(task_data.get("day_off_ot"))
	selected_days_only = cint(task_data.get("selected_days_only"))

	validation_logs = []
	day_off_ot_warning = ""
	if day_off_ot and not frappe.db.get_value("Operations Shift", shift, "day_off_ot_allowed"):
		day_off_ot_warning = f"<br><br><b>Note:</b> This {shift} prohibits Day Off OT."

	if not employees:
		frappe.throw("Employees must be selected.")

	# An Over-Time-only cell sends an entry with a blank employee.
	employees = [obj for obj in employees if obj.get("employee")]
	if not employees:
		frappe.throw(_("The selected cell cannot be scheduled as Basic. Use 'Change Employee Schedule (OT)' or 'Change Employee Schedule (Others)' for Over-Time / Client Event cells."))

	employee_list = list({obj["employee"] for obj in employees})
	on_leave = leave_dates(employee_list, start_date)


	def expand(last_day):
		rows = []
		for emp in employee_list:
			for day in days_between(start_date, last_day):
				if day not in on_leave.get(emp, []):
					rows.append({"employee": emp, "date": str(day)})
		return rows


	if project_end_date and not end_date:
		project = frappe.db.get_value("Operations Shift", shift, "project")
		if frappe.db.exists("Contracts", {"project": project}):
			contract, contract_end = frappe.db.get_value("Contracts", {"project": project}, ["name", "end_date"])
			if not contract_end:
				validation_logs.append("Please set contract end date for contract: {contract}".format(contract=contract))
			else:
				end_date = contract_end
				employees = expand(end_date)
		else:
			validation_logs.append("No contract linked with project {project}".format(project=project))
	elif end_date and not project_end_date:
		end_date = getdate(end_date)
		employees = expand(end_date)
	elif not end_date and not project_end_date and selected_days_only:
		employees = [
			{"employee": obj.get("employee"), "date": str(getdate(obj.get("date")))}
			for obj in employees
			if getdate(obj.get("date")) not in on_leave.get(obj.get("employee"), [])
		]
	elif not project_end_date and not end_date and not selected_days_only:
		end_date = getdate(employees[-1].get("date")) if employees else get_last_day(getdate(start_date))
		employees = expand(end_date)
	elif project_end_date and end_date:
		validation_logs.append("Please select either the project end date or set a custom date. You cannot set both!")

	# The month is taken from the dates being scheduled (end_date is empty in Selected-Days mode).
	assigned_dates = [getdate(e.get("date")) for e in employees if e.get("date")]
	ref_date = min(assigned_dates) if assigned_dates else getdate(start_date)
	month_start = get_first_day(ref_date)
	month_end = get_last_day(ref_date)

	for obj in employee_list:
		rdo_count = frappe.db.count("Employee Schedule", {
			"employee": obj, "employee_availability": "Day Off", "date": ["between", [month_start, month_end]],
		})
		obj_dates = [getdate(e.get("date")) for e in employees if e.get("employee") == obj]
		overwritten_rdo_count = 0
		if obj_dates:
			overwritten_rdo_count = frappe.db.count("Employee Schedule", {
				"employee": obj, "employee_availability": "Day Off", "date": ["in", obj_dates],
			})

		# Rule: a month needs at least one Day Off when the employee works the majority of it
		# and has no approved Annual Leave in it.
		is_violating_rdo_policy = False
		if rdo_count == 0 or (rdo_count <= 1 and overwritten_rdo_count > 0 and not keep_days_off):
			emp_details = frappe.db.get_value("Employee", obj, ["date_of_joining", "relieving_date"], as_dict=True)
			if emp_details:
				month_days = date_diff(month_end, month_start) + 1
				majority_days = (month_days // 2) + 1
				doj = emp_details.get("date_of_joining")
				relieving_date = emp_details.get("relieving_date")
				days_after_joining = month_days
				if doj and getdate(doj) > month_start:
					days_after_joining = date_diff(month_end, getdate(doj)) + 1 if getdate(doj) <= month_end else 0
				days_before_relieving = month_days
				if relieving_date and getdate(relieving_date) < month_end:
					days_before_relieving = date_diff(getdate(relieving_date), month_start) + 1 if getdate(relieving_date) >= month_start else 0
				exceeds_majority = (days_after_joining > majority_days) or (days_before_relieving > majority_days)
				leave_count = frappe.db.count("Leave Application", {
					"employee": obj, "leave_type": "Annual Leave", "status": "Approved",
					"from_date": ["<=", month_end], "to_date": [">=", month_start],
				})
				if exceeds_majority and leave_count == 0:
					is_violating_rdo_policy = True

		if overwritten_rdo_count > 0 and not keep_days_off:
			if rdo_count <= 1 and is_violating_rdo_policy:
				validation_logs.append(f"<li><b>{obj}</b>'s total scheduled day off for this full calendar month will be less than 1. Please assign a day off before overwriting.</li>")
			existing_rdos = frappe.get_all("Employee Schedule", filters={
				"employee": obj, "employee_availability": "Day Off", "date": ["in", obj_dates],
			}, pluck="name")
			if existing_rdos and frappe.db.exists("Employee Schedule", {
				"relieving_employee_schedule": ["in", existing_rdos], "docstatus": ["!=", 2],
			}):
				validation_logs.append("<li>A Reliever is currently set for this day. Please adjust the shift of the reliever before re-assigning the original staff to Working to the selected Operations Shift.</li>")

		pref = frappe.db.get_value("Employee", obj, "custom_day_off_preference")
		if day_off_ot and pref == "Day Off":
			emp_name = frappe.db.get_value("Employee", obj, "employee_name") or obj
			if obj_dates:
				from_date, to_date = str(min(obj_dates)), str(max(obj_dates))
			else:
				from_date = str(getdate(start_date))
				to_date = str(getdate(end_date)) if end_date else from_date
			link = "/app/shift-request/new?" + frappe.utils.urlencode({
				"employee": obj, "employee_name": emp_name, "purpose": "Day Off Overtime",
				"from_date": from_date, "to_date": to_date, "status": "Draft",
			})
			shift_req_link = f"<a href='{link}' target='_blank' style='text-decoration: underline; font-weight: bold;'>Shift Request</a>"
			validation_logs.append(f"<li><b>{obj}</b>'s Day Off Preference has been set as 'Day Off'. Please assign other employee or create {shift_req_link} for Day Off OT.</li>")

		if day_off_ot and pref == "Day Off OT" and rdo_count == 0 and is_violating_rdo_policy:
			validation_logs.append(f"<li><b>{obj}</b>'s total scheduled day off for this full calendar month is 0. Please assign a day off.</li>")

	if validation_logs:
		msg = "<ul style='padding-left: 20px;'>" + "".join(
			log if log.startswith("<li>") else f"<li>{log}</li>" for log in validation_logs
		) + "</ul>"
		frappe.log_error(message=msg, title="Roster Schedule Validation")
		frappe.throw(msg, title="Roster Schedule")

	result["working_batches"] = [{
		"employees": employees,
		"shift": shift,
		"operations_role": operations_role,
		"otRoster": otRoster,
		"start_date": str(start_date) if start_date else None,
		"end_date": str(end_date) if end_date else None,
		"keep_days_off": keep_days_off,
		"keep_days_off_ot": keep_days_off_ot,
		"day_off_ot": day_off_ot,
		"employee_list": employee_list,
		"day_off_ot_warning": day_off_ot_warning,
	}]
except frappe.ValidationError as e:
	frappe.throw(str(e))
except Exception as e:
	frappe.log_error(title="Roster - Check Schedule Staff", message=frappe.get_traceback())
	frappe.throw(str(e))
''',
	"Roster - Remove Schedules": r'''# Roster page "Unschedule": deletes schedules of the selected employees.
# Ported from roster.py unschedule_staff (staging 829a13bfd, lines 1298-1348).
# Rules kept:
# - Removing Basic also removes Over-Time; any other roster type removes only that type.
# - Without selected days a start date is required; cells before it are ignored.
# - An end date removes every day from start to end; "never end" removes everything from start.
import json

getdate = frappe.utils.getdate
cint = frappe.utils.cint

try:
	employees = task_data.get("employees") or []
	if isinstance(employees, str):
		employees = json.loads(employees)
	if not employees:
		frappe.throw(_("Employees must be selected."))
	start_date = task_data.get("start_date")
	end_date = task_data.get("end_date")
	roster_type = task_data.get("roster_type")
	if not cint(task_data.get("selected_days_only")) and not start_date:
		frappe.throw(_("Must provide a start date if selected days are not targetted"))

	employee_list = list({obj["employee"] for obj in employees})
	roster_types = ["Basic", "Over-Time"] if roster_type == "Basic" else [roster_type]

	if cint(task_data.get("never_end")):
		frappe.db.delete("Employee Schedule", {
			"employee": ["in", employee_list], "date": [">=", getdate(start_date)], "roster_type": ["in", roster_types],
		})
	else:
		if end_date:
			days = frappe.utils.date_diff(getdate(end_date), getdate(start_date)) + 1
			pairs = [(emp, frappe.utils.add_days(getdate(start_date), i)) for emp in employee_list for i in range(days)]
		else:
			pairs = [(i["employee"], getdate(i["date"])) for i in employees if not start_date or getdate(i["date"]) >= getdate(start_date)]
		by_date = {}
		for emp, day in pairs:
			by_date.setdefault(day, set()).add(emp)
		for day, emps in by_date.items():
			frappe.db.delete("Employee Schedule", {"employee": ["in", list(emps)], "date": day, "roster_type": ["in", roster_types]})
except frappe.ValidationError as e:
	frappe.throw(str(e))
except Exception as e:
	frappe.log_error(title="Roster - Remove Schedules", message=frappe.get_traceback())
	frappe.throw(str(e))
''',
	"Roster - Request Suspension": r'''# Roster page "Suspend": puts each selected day into the suspension approval.
# Ported from roster.py suspend_employee_action (staging 829a13bfd, lines 3295-3363).
# Rules kept:
# - Repeat Weekly on the chosen weekdays, or Monthly on the same day, until repeat-till,
#   or until the project's expected end date (else the month end) with the project option.
# - An existing Basic row moves to Pending Suspension; availability is unchanged until approved.
# - A day without a Basic row gets a Working whole-day row in Pending Suspension.
# The save starts "Employee Schedule Approval - v1" through its On Update start.
import json

getdate = frappe.utils.getdate
cint = frappe.utils.cint
add_days = frappe.utils.add_days


def target_dates(employee, base_date):
	if cint(task_data.get("selected_dates")):
		return [base_date]
	if cint(task_data.get("project_end_date")):
		project = frappe.db.get_value("Employee", employee, "project")
		end = frappe.db.get_value("Project", project, "expected_end_date") if project else None
		end = getdate(end) if end else frappe.utils.get_last_day(base_date)
	elif task_data.get("repeat_till"):
		end = getdate(task_data.get("repeat_till"))
	else:
		end = base_date
	week_days = task_data.get("week_days") or []
	if isinstance(week_days, str):
		week_days = json.loads(week_days)
	freq = task_data.get("repeat_freq")
	if freq == "Weekly" and week_days:
		days = [add_days(base_date, i) for i in range(frappe.utils.date_diff(end, base_date) + 1)]
		return [d for d in days if d.strftime("%A") in week_days]
	if freq == "Monthly":
		out, i = [], 0
		while frappe.utils.add_months(base_date, i) <= end:
			out.append(frappe.utils.add_months(base_date, i))
			i += 1
		return out
	return [base_date]


try:
	employees = task_data.get("employees") or []
	if isinstance(employees, str):
		employees = json.loads(employees)
	for item in employees:
		employee = item["employee"]
		for day in target_dates(employee, getdate(item["date"])):
			date = str(day)
			name = frappe.db.get_value("Employee Schedule", {"employee": employee, "date": date, "roster_type": "Basic"}, "name")
			if name:
				schedule = frappe.get_doc("Employee Schedule", name)
				schedule.workflow_state = "Pending Suspension"
				schedule.save()
			else:
				emp = frappe.db.get_value("Employee", employee, ["employee_name", "department"], as_dict=True)
				frappe.get_doc({
					"doctype": "Employee Schedule",
					"employee": employee,
					"employee_name": emp.employee_name,
					"department": emp.department,
					"date": date,
					"employee_availability": "Working",
					"workflow_state": "Pending Suspension",
					"roster_type": "Basic",
					"start_datetime": f"{date} 00:00:00",
					"end_datetime": f"{date} 23:59:59",
				}).insert()
except frappe.ValidationError as e:
	frappe.throw(str(e))
except Exception as e:
	frappe.log_error(title="Roster - Request Suspension", message=frappe.get_traceback())
	frappe.throw(str(e))
''',
	"Roster - Update Day Off OT (Others)": r'''# Roster page "Change Employee Schedule (Others)": sets Day Off OT on Client Event or
# On-the-job Training Basic schedules.
# Ported from roster.py update_others_schedule (staging 829a13bfd, lines 763-840).
# Rules kept:
# - Only Operations Manager, Projects Manager, Site Supervisor, Shift Manager or Shift Supervisor.
# - Category is Client Event or On-the-job Training; each cell must have a Basic row of it.
# - Any missing row refuses the whole request.
import json

cint = frappe.utils.cint
ALLOWED_ROLES = {"Operations Manager", "Projects Manager", "Site Supervisor", "Shift Manager", "Shift Supervisor"}
CATEGORIES = ("Client Event", "On-the-job Training")

try:
	if not ALLOWED_ROLES & set(frappe.get_roles()):
		frappe.throw(_("Insufficient permissions to update schedule."))
	employees = task_data.get("employees") or []
	if isinstance(employees, str):
		employees = json.loads(employees)
	if not employees:
		frappe.throw(_("No employees selected."))
	category = task_data.get("category")
	if category not in CATEGORIES:
		frappe.throw(_("Invalid category. Must be 'Client Event' or 'On-the-job Training'."))
	day_off_ot = cint(task_data.get("day_off_ot"))

	names, errors = [], []
	for entry in employees:
		employee, date = entry.get("employee"), entry.get("date")
		if not employee or not date:
			errors.append(f"Missing employee or date in entry: {entry}")
			continue
		name = frappe.db.get_value("Employee Schedule", {
			"employee": employee, "date": date, "employee_availability": category, "roster_type": "Basic",
		}, "name")
		if not name:
			emp_name = frappe.db.get_value("Employee", employee, "employee_name") or employee
			errors.append(f"No {category} schedule found for {emp_name} on {date}.")
			continue
		names.append(name)
	if errors:
		frappe.throw("<ul>" + "".join(f"<li>{e}</li>" for e in errors) + "</ul>", title=_("Schedule Update Failed"))
	for name in names:
		frappe.db.set_value("Employee Schedule", name, "day_off_ot", day_off_ot)
	result["updated_count"] = len(names)
except frappe.ValidationError as e:
	frappe.throw(str(e))
except Exception as e:
	frappe.log_error(title="Roster - Update Day Off OT (Others)", message=frappe.get_traceback())
	frappe.throw(str(e))
''',
	"Roster - Write Days Off": r'''# Roster page "Day Off" (Day Off or Client Day Off), with an optional reliever.
# Ported from roster.py dayoff (staging 829a13bfd, lines 2194-2471),
# check_day_off_preference_validation (2006-2138), check_client_day_off_eligibility (2141-2191),
# get_shift_details_of_employee (2575-2617), reliever_roster_assignment (2480-2572)
# and api/mobile/roster.py month_range (230).
# Rules kept:
# - A request needs a repeat-till date, the project end date option, or selected dates.
# - Repeated days are only written after today; selected dates are written only after today.
# - An employee cannot relieve themselves. A weekend-only reliever covers Fridays and Saturdays only.
# - Day Off Preference "Day Off OT": a Day Off is refused when the month already has a Day Off;
#   the message links a Shift Request for "Assign Day Off".
# - Client Day Off before the Day Off quota is used is allowed, with a warning.
# - Writing a Day Off clears day_off_ot on the first flagged row from that date to month end.
# - A reliever needs a Day Off in each covered month, unless they had Annual Leave in it or work
#   at most half of it; the reliever is rostered Basic on each covered day, on the shift and role
#   the employee had, with the relief flags (Friday/Saturday is weekend relief).
# Output: result["working_batches"] (reliever rows) for "Roster - Write Working Schedules".
import json
from datetime import datetime

getdate = frappe.utils.getdate
cint = frappe.utils.cint
cstr = frappe.utils.cstr
add_days = frappe.utils.add_days
date_diff = frappe.utils.date_diff
get_first_day = frappe.utils.get_first_day
get_last_day = frappe.utils.get_last_day
WEEKEND_RELIEVER_DAYS = (4, 5)  # Friday, Saturday; same as employee_map.WEEKEND_RELIEVER_DAYS


def every_day(start, end):
	start, end = getdate(start), getdate(end)
	return [add_days(start, i) for i in range(date_diff(end, start) + 1)]


def month_range(start, end):
	"""Same day of the month as start, once a month, clamped to the month end (pandas version kept its quirks)."""
	start, end = getdate(start), getdate(end)
	month = get_first_day(start)
	if start.day == 1:
		month = frappe.utils.add_months(month, -1)
	out = []
	while month <= end:
		out.append(min(add_days(month, start.day - 1), get_last_day(month)))
		month = frappe.utils.add_months(month, 1)
	return out


def contract_end(employee, required):
	project = frappe.db.get_value("Employee", employee, "project")
	if project and frappe.db.exists("Contracts", {"project": project}):
		contract, end = frappe.db.get_value("Contracts", {"project": project}, ["name", "end_date"])
		if not end and required:
			frappe.throw(_("No end date set for contract {contract}".format(contract=contract)))
		return getdate(end) if end else None
	if required and not project:
		frappe.throw(_("Employee {0} has no project assigned to determine project end date.".format(employee)))
	if required:
		frappe.throw(_("No contract linked with project {project} to determine project end date.".format(project=project)))
	return None


def check_preference(employee, dates, attempt_type):
	if attempt_type != "Day Off" or not dates:
		return None
	emp = frappe.db.get_value("Employee", employee, ["employee_name", "custom_day_off_preference"], as_dict=True)
	if not emp or emp.custom_day_off_preference != "Day Off OT":
		return None
	months = {(getdate(d).year, getdate(d).month): getdate(d) for d in dates}
	for day in months.values():
		if frappe.db.count("Employee Schedule", {
			"employee": employee, "employee_availability": "Day Off",
			"date": ["between", [get_first_day(day), get_last_day(day)]],
		}):
			link = "/app/shift-request/new?" + frappe.utils.urlencode({
				"employee": employee, "employee_name": emp.employee_name or employee, "purpose": "Assign Day Off",
				"from_date": str(min(getdate(d) for d in dates)), "to_date": str(max(getdate(d) for d in dates)),
				"status": "Draft",
			})
			return (f"<li><b>{employee}</b>'s Day Off Preference has been set as 'Day Off OT'. Please create "
				f"<a href='{link}' target='_blank' style='text-decoration: underline; font-weight: bold;'>Shift Request</a> for Day Off.</li>")
	return None


def warn_client_day_off(employee, date):
	category, quota = frappe.db.get_value("Employee", employee, ["day_off_category", "number_of_days_off"]) or (None, None)
	if not category or not cint(quota):
		return
	day = getdate(date)
	if category == "Monthly":
		start, end = get_first_day(day), get_last_day(day)
		msg = _("Total day off for this calendar month has not been utilized fully. Please assign a Day Off first.")
	else:
		start = add_days(day, -((day.weekday() + 1) % 7))  # week starts on Sunday
		end = add_days(start, 6)
		msg = _("Total day off for this week has not been utilized fully. Please assign a Day Off first.")
	if frappe.db.count("Employee Schedule", {"employee": employee, "employee_availability": "Day Off", "date": ["between", [start, end]]}) >= cint(quota):
		return
	name = frappe.db.get_value("Employee", employee, "employee_name") or employee
	frappe.msgprint(_("{0} ({1}) on {2}: {3}").format(name, employee, date, msg), title=_("Client Day Off Warning"), indicator="orange")


def covered_shift(employee, date):
	"""What the employee was rostered on that day before the Day Off, else their default shift."""
	row = frappe.db.get_value("Employee Schedule", {"employee": employee, "date": date},
		["name", "date", "shift", "operations_role", "start_datetime", "end_datetime"], as_dict=True)
	if row:
		return row
	project, shift, designation = frappe.db.get_value("Employee", employee, ["project", "shift", "designation"])
	if not shift:
		frappe.log_error(message=f"Employee {employee} has no default shift assigned.", title="Get Shift Details")
		return None
	start_time, end_time = frappe.db.get_value("Operations Shift", shift, ["start_time", "end_time"])
	role = frappe.db.get_value("Operations Role", {"shift": shift, "project": project, "post_name": designation}, "name") \
		or frappe.db.get_value("Operations Role", {"shift": shift, "status": "Active"}, "name")
	return frappe._dict(
		date=getdate(date), shift=shift, operations_role=role,
		start_datetime=datetime.strptime(f"{date} {start_time}", "%Y-%m-%d %H:%M:%S"),
		end_datetime=datetime.strptime(f"{date} {end_time}", "%Y-%m-%d %H:%M:%S"),
	)


def check_reliever_has_day_off(reliever, covered):
	emp = frappe.db.get_value("Employee", reliever, ["employee_name", "date_of_joining", "relieving_date"], as_dict=True)
	if not emp:
		return
	joined = getdate(emp.date_of_joining) if emp.date_of_joining else None
	leaves = getdate(emp.relieving_date) if emp.relieving_date else None
	for day in {get_first_day(getdate(r.date)) for r in covered if r and r.get("date")}:
		start, end = day, get_last_day(day)
		active_days = date_diff(min(end, leaves) if leaves else end, max(start, joined) if joined else start) + 1
		if (
			not frappe.db.count("Employee Schedule", {"employee": reliever, "employee_availability": "Day Off", "date": ["between", [start, end]]})
			and not frappe.db.count("Leave Application", {"employee": reliever, "leave_type": "Annual Leave", "status": "Approved",
				"from_date": ["<=", end], "to_date": [">=", start]})
			and active_days > (date_diff(end, start) + 1) / 2.0
		):
			frappe.throw(_("{0} total scheduled day off for this full calender month is 0. Please assign a day off.").format(emp.employee_name or reliever))


def run():
	employees = task_data.get("employees") or []
	if isinstance(employees, str):
		employees = json.loads(employees)
	selected_dates = cint(task_data.get("selected_dates"))
	project_end_date = cint(task_data.get("project_end_date"))
	repeat_till = task_data.get("repeat_till")
	repeat = cint(task_data.get("repeat"))
	repeat_freq = task_data.get("repeat_freq")
	week_days = task_data.get("week_days") or []
	if isinstance(week_days, str):
		week_days = json.loads(week_days)
	reliever = task_data.get("selected_reliever")
	availability = "Client Day Off" if cint(task_data.get("client_day_off")) else "Day Off"
	today = getdate(frappe.utils.today())

	if not repeat_till and not project_end_date and not selected_dates:
		frappe.throw(_("Please select either a repeat till date, check the project end date option, or select specific dates."))

	weekend_only = False
	if reliever:
		if reliever in [e["employee"] for e in employees]:
			frappe.throw(_("An employee cannot be assigned as their own reliever."))
		is_weekend, is_global = frappe.db.get_value("Employee", reliever, ["custom_is_weekend_reliever", "custom_is_reliever"])
		weekend_only = cint(is_weekend) and not cint(is_global)

	# (employee, date) pairs to write, in request order
	targets = []
	for e in employees:
		if selected_dates:
			targets.append((e["employee"], str(getdate(e["date"])), True))
			continue
		end = getdate(repeat_till) if repeat_till and not project_end_date else contract_end(e["employee"], True)
		if not end:
			frappe.throw(_("An end date for the Day Off repetition must be established."))
		if repeat and repeat_freq == "Weekly":
			days = [d for d in every_day(e["date"], end) if d.strftime("%A") in week_days]
		elif repeat and repeat_freq == "Monthly":
			days = month_range(e["date"], end)
		else:
			days = []
		targets += [(e["employee"], str(d), False) for d in days if d > today]

	by_employee = {}
	for employee, date, _selected in targets:
		by_employee.setdefault(employee, []).append(date)
	errors = []
	for employee, dates in by_employee.items():
		if reliever and weekend_only and any(getdate(d).weekday() not in WEEKEND_RELIEVER_DAYS for d in dates):
			frappe.throw("Validation Error: Weekend Relievers can only be assigned on Fridays and Saturdays.")
		error = check_preference(employee, dates, availability)
		if error:
			errors.append(error)
	if errors:
		frappe.throw("<ul style='padding-left: 20px;'>" + "".join(errors) + "</ul>", title="Day Off Preference Validation Mismatch")

	projects = {emp: frappe.db.get_value("Employee", emp, "project") or "" for emp in by_employee}
	covered, placeholders, params, seen = [], [], [], set()
	owner, creation = frappe.session.user, frappe.utils.now()
	for employee, date, selected in targets:
		if selected or (employee, date) not in seen:
			row = covered_shift(employee, date)
			if selected or row not in covered:
				covered.append(row)
		seen.add((employee, date))
		if getdate(date) <= today:
			continue
		if availability == "Client Day Off":
			warn_client_day_off(employee, date)
		placeholders.append("(%s, %s, %s, '', '', %s, '', %s, '', '', 'Basic', 0, %s, %s, %s, %s)")
		params += [f"{date}_{employee}_Basic", employee, date, projects.get(employee, ""), availability, owner, owner, creation, creation]
		flagged = frappe.db.get_value("Employee Schedule", {
			"employee": employee, "day_off_ot": 1, "date": ["between", [getdate(date), get_last_day(getdate(date))]],
		}, "name")
		if flagged:
			frappe.db.set_value("Employee Schedule", flagged, "day_off_ot", 0)

	if placeholders:
		frappe.db.sql(
			"INSERT INTO `tabEmployee Schedule` (`name`, `employee`, `date`, `shift`, `site`, `project`, `shift_type`, "
			"`employee_availability`, `operations_role`, `post_abbrv`, `roster_type`, `day_off_ot`, `owner`, `modified_by`, "
			"`creation`, `modified`) VALUES " + ",\n".join(placeholders) + """
			ON DUPLICATE KEY UPDATE
			modified_by = VALUES(modified_by), modified = VALUES(modified), operations_role = '', post_abbrv = '',
			roster_type = 'Basic', shift = '', project = VALUES(project), site = '', shift_type = '', day_off_ot = 0,
			client_event = '', reference_doctype = '', reference_docname = '', event_staff = '', event_location = '',
			is_event_schedule = 0, on_the_job_training = NULL, is_annual_leave_reliever = 0, leave_application = NULL,
			employee_availability = VALUES(employee_availability)
			""",
			values=params,
		)

	batches = []
	if reliever:
		if not frappe.db.exists("Employee", reliever):
			frappe.msgprint(f"Reliever with Employee ID {reliever} not found.")
		else:
			check_reliever_has_day_off(reliever, covered)
			for row in covered:
				if not (row and row.get("shift") and row.get("operations_role") and row.get("start_datetime") and row.get("date")):
					frappe.log_error(message=f"Skipping reliever assignment due to incomplete roster_data: {row}", title="Reliever Assignment")
					continue
				date = cstr(getdate(row.date))
				relief = {}
				if row.get("name"):
					weekend = getdate(date).weekday() in WEEKEND_RELIEVER_DAYS
					relief = {"is_relieving_schedule": 1, "relieving_employee_schedule": row.name,
						"is_day_off_reliever": cint(not weekend), "is_weekend_reliever": cint(weekend)}
				batches.append({
					"employees": [{"employee": reliever, "date": date}], "shift": row.shift,
					"operations_role": row.operations_role, "otRoster": "false", "start_date": date,
					"keep_days_off": 0, "day_off_ot": 0, "employee_list": [reliever], "relief": relief,
				})
	result["working_batches"] = batches
	result["has_reliever_batches"] = bool(batches)


try:
	run()
except frappe.ValidationError as e:
	frappe.throw(str(e))
except Exception as e:
	frappe.log_error(title="Roster - Write Days Off", message=frappe.get_traceback())
	frappe.throw(str(e))
''',
	"Roster - Write Working Schedules": r'''# Writes Working schedules (Basic or Over-Time) for every batch in task_data["working_batches"].
# Batches come from "Roster - Check Schedule Staff", "Roster - Check Schedule Overtime" and
# "Roster - Write Days Off" (weekend and day-off relievers).
# Ported from roster.py extreme_schedule (staging 829a13bfd, lines 846-1180) and
# validate_overfilled_post (1183-1206).
# Rules kept:
# - An end date expands the selection to every day from start to end.
# - keep_days_off skips days that are already Day Off; keep_days_off_ot keeps the flag of a
#   Basic row that has day_off_ot.
# - Hours are resolved per date (a post can run different hours on one weekday).
# - A request that overlaps an existing Working schedule of the other roster type is refused.
# - Over-Time needs a Basic Working row on the same day and must not overlap it.
# - A post filled beyond its active Operations Posts is written, then reported.
# Output: result["overtime_names"] for "Employee Schedule - Hold Double Shifts".
import json
from collections import defaultdict
from datetime import datetime, timedelta

from one_fm.operations.doctype.operations_shift.operations_shift import resolve_shift_timing

getdate = frappe.utils.getdate
cint = frappe.utils.cint
add_days = frappe.utils.add_days

INSERT_COLUMNS = (
	"`name`, `employee`, `employee_name`, `department`, `date`, `shift`, `site`, `project`, `shift_type`, "
	"`employee_availability`, `operations_role`, `post_abbrv`, `roster_type`, `day_off_ot`, `start_datetime`, "
	"`end_datetime`, `owner`, `modified_by`, `creation`, `modified`, `is_relieving_schedule`, "
	"`relieving_employee_schedule`, `is_day_off_reliever`, `is_weekend_reliever`"
)
ROW_PLACEHOLDER = "(%s, %s, %s, %s, %s, %s, %s, %s, %s, 'Working', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
# Every row becomes Working. A Working row never keeps a Client Event or OJT link, and the
# relief flags are rewritten from the batch (0 unless the batch is a reliever batch).
ON_DUPLICATE = """
	ON DUPLICATE KEY UPDATE
	modified_by = VALUES(modified_by),
	modified = VALUES(modified),
	operations_role = VALUES(operations_role),
	post_abbrv = VALUES(post_abbrv),
	roster_type = VALUES(roster_type),
	shift = VALUES(shift),
	project = VALUES(project),
	site = VALUES(site),
	reference_docname = IF(employee_availability = 'Client Event' OR reference_doctype = 'On the Job Training', NULL, reference_docname),
	reference_doctype = IF(employee_availability = 'Client Event' OR reference_doctype = 'On the Job Training', NULL, reference_doctype),
	client_event = IF(employee_availability = 'Client Event', NULL, client_event),
	event_staff = IF(employee_availability = 'Client Event', NULL, event_staff),
	event_location = IF(employee_availability = 'Client Event', NULL, event_location),
	is_event_schedule = IF(employee_availability = 'Client Event', 0, is_event_schedule),
	on_the_job_training = NULL,
	shift_type = VALUES(shift_type),
	day_off_ot = VALUES(day_off_ot),
	employee_availability = 'Working',
	start_datetime = VALUES(start_datetime),
	end_datetime = VALUES(end_datetime),
	is_relieving_schedule = VALUES(is_relieving_schedule),
	relieving_employee_schedule = VALUES(relieving_employee_schedule),
	is_day_off_reliever = VALUES(is_day_off_reliever),
	is_weekend_reliever = VALUES(is_weekend_reliever),
	is_annual_leave_reliever = 0,
	leave_application = NULL
"""


def fmt(value):
	return value.strftime("%d-%m-%Y %-I %p")


def overlaps(requested, existing):
	"""Same test as extreme_schedule: the existing shift sits inside, or covers, the requested one."""
	same_end_day = existing.end_datetime.date() == requested["end_datetime"].date()
	if not same_end_day:
		return False
	return (
		(requested["start_datetime"] <= existing.start_datetime and existing.end_datetime <= requested["end_datetime"])
		or (existing.start_datetime >= requested["start_datetime"] and requested["end_datetime"] <= existing.end_datetime)
		or (requested["start_datetime"] >= existing.start_datetime and existing.end_datetime >= requested["end_datetime"])
	)


def write_batch(batch, owner, creation):
	employees = batch.get("employees") or []
	if isinstance(employees, str):
		employees = json.loads(employees)
	if not employees:
		frappe.throw(_("Please select employees before rostering"))

	shift = batch.get("shift")
	operations_role = batch.get("operations_role")
	day_off_ot = cint(batch.get("day_off_ot"))
	roster_type = "Over-Time" if batch.get("otRoster") == "true" else "Basic"
	relief = batch.get("relief") or {}
	day_off_ot_warning = batch.get("day_off_ot_warning") or ""
	shift_doc = frappe.get_doc("Operations Shift", shift)
	role_doc = frappe.get_doc("Operations Role", operations_role)

	if batch.get("end_date"):
		start, end = getdate(batch.get("start_date")), getdate(batch.get("end_date"))
		expanded = []
		for emp in list({i["employee"] for i in employees}):
			current = start
			while current <= end:
				expanded.append({"employee": emp, "date": str(current)})
				current += timedelta(days=1)
		if expanded:
			employees = expanded

	if cint(batch.get("keep_days_off")):
		days_off = {}
		for row in frappe.get_all("Employee Schedule", filters={
			"employee": ["in", [i["employee"] for i in employees]],
			"date": ["in", [i["date"] for i in employees]],
			"employee_availability": "Day Off",
		}, fields=["employee", "date"]):
			days_off.setdefault(row.employee, []).append(str(row.date))
		kept = [i for i in employees if i.get("date") not in days_off.get(i.get("employee"), [])]
		if days_off and kept:
			employees = kept

	if cint(batch.get("keep_days_off_ot")):
		flagged = {
			(row.employee, str(row.date))
			for row in frappe.get_all("Employee Schedule", filters={
				"employee": ["in", [i["employee"] for i in employees]],
				"date": ["in", [i["date"] for i in employees]],
				"roster_type": "Basic",
				"day_off_ot": 1,
			}, fields=["employee", "date"])
		}
		for i in employees:
			if (i["employee"], i["date"]) in flagged:
				i["day_off_ot"] = 1

	employee_list = batch.get("employee_list") or list({i["employee"] for i in employees})
	employees_dict = {
		row.name: row
		for row in frappe.get_all("Employee", filters={"name": ["in", employee_list]},
			fields=["name", "employee_name", "department", "date_of_joining", "relieving_date"])
	}

	timing_cache = {}

	def schedule_timing(date):
		if date not in timing_cache:
			timing = resolve_shift_timing(shift_doc, date)
			end_day = add_days(date, 1) if timing.start_time > timing.end_time else date
			timing_cache[date] = (
				timing.shift_type,
				datetime.strptime(f"{date} {timing.start_time}", "%Y-%m-%d %H:%M:%S"),
				datetime.strptime(f"{end_day} {timing.end_time}", "%Y-%m-%d %H:%M:%S"),
			)
		return timing_cache[date]

	by_employee = {}
	for i in employees:
		detail = employees_dict.get(i.get("employee"))
		if not (detail and detail.date_of_joining):
			frappe.log_error(message=f"Employee {i.get('employee')} missing details or date_of_joining.", title="Extreme Schedule Data Prep")
			continue
		day = getdate(i.get("date"))
		if getdate(detail.date_of_joining) <= day and (not detail.relieving_date or day <= getdate(detail.relieving_date)):
			shift_type, start_dt, end_dt = schedule_timing(i["date"])
			by_employee.setdefault(i["employee"], []).append({
				"date": i["date"], "shift_type": shift_type,
				"start_datetime": start_dt, "end_datetime": end_dt, "day_off_ot": i.get("day_off_ot"),
			})

	errors = ""
	for emp, dates in by_employee.items():
		existing_rows = frappe.get_all("Employee Schedule", filters={
			"employee": emp, "date": ["in", [d["date"] for d in dates]], "roster_type": ["!=", roster_type],
			"employee_availability": "Working",
		}, fields=["name", "date", "start_datetime", "end_datetime", "roster_type"])
		for existing in existing_rows:
			for requested in dates:
				if requested["date"] == str(existing.date) and existing.start_datetime and overlaps(requested, existing):
					errors += (
						f"{emp}, {existing.date}, Requested: <b>{fmt(requested['start_datetime'])} to {fmt(requested['end_datetime'])}</b>, "
						f"Existing: <b>{fmt(existing.start_datetime)} to {fmt(existing.end_datetime)} ({existing.roster_type})</b><hr>\n"
					)
	if errors:
		start_time, end_time = frappe.db.get_value("Operations Shift", shift, ["start_time", "end_time"])
		frappe.throw(
			f"Some of the schedules you requested with shift <b>{shift}: {start_time} - {end_time}</b> intersect with existing schedule shift time.<br>"
			"Below list shows: Employee, Date, Requested Schedule and Existing Schedule.<hr>" + errors
		)

	all_dates = sorted({d["date"] for dates in by_employee.values() for d in dates})
	post_number = frappe.db.count("Operations Post", {"status": "Active", "site_shift": shift_doc.name, "post_template": role_doc.name})
	already_scheduled = {}
	if all_dates:
		for row in frappe.get_all("Employee Schedule", filters={
			"shift": shift_doc.name, "employee_availability": "Working", "date": ["in", all_dates],
		}, fields=["date", "count(name) as schedule_count"], group_by="date"):
			already_scheduled[str(row.date)] = row.schedule_count
	adding = defaultdict(int)
	for dates in by_employee.values():
		for d in dates:
			adding[d["date"]] += 1

	placeholders, params, names = [], [], []
	omitted_days, skipped_no_basic, skipped_overlap = set(), [], []
	for emp, dates in by_employee.items():
		for d in dates:
			if roster_type == "Over-Time":
				basic = frappe.db.get_value("Employee Schedule", {
					"employee": emp, "date": d["date"], "roster_type": "Basic", "employee_availability": "Working",
				}, ["start_datetime", "end_datetime"])
				if not basic:
					skipped_no_basic.append(f"{emp} on {d['date']}")
					continue
				if not (d["end_datetime"] <= basic[0] or d["start_datetime"] >= basic[1]):
					skipped_overlap.append(f"{emp} on {d['date']}")
					continue
			if cint(already_scheduled.get(d["date"], 0)) + adding[d["date"]] > post_number:
				omitted_days.add(d["date"])
			detail = employees_dict.get(emp)
			name = f"{d['date']}_{emp}_{roster_type}"
			names.append(name)
			placeholders.append(ROW_PLACEHOLDER)
			params.extend([
				name, emp, detail.employee_name, detail.department, d["date"], shift_doc.name, shift_doc.site,
				shift_doc.project, d.get("shift_type") or shift_doc.shift_type, role_doc.name, role_doc.post_abbrv,
				roster_type, cint(d.get("day_off_ot") or day_off_ot), d["start_datetime"], d["end_datetime"],
				owner, owner, creation, creation,
				cint(relief.get("is_relieving_schedule")), relief.get("relieving_employee_schedule"),
				cint(relief.get("is_day_off_reliever")), cint(relief.get("is_weekend_reliever")),
			])

	if placeholders:
		frappe.db.sql(
			f"INSERT INTO `tabEmployee Schedule` ({INSERT_COLUMNS}) VALUES " + ",\n".join(placeholders) + ON_DUPLICATE,
			values=params,
		)

	if skipped_no_basic:
		frappe.msgprint("Over-Time schedule was not created for the following because no Basic schedule exists:<br>" + "<br>".join(skipped_no_basic))
	if skipped_overlap:
		frappe.msgprint("Over-Time schedule was not created for the following because it overlaps with Basic schedule:<br>" + "<br>".join(skipped_overlap))
	if omitted_days:
		days = ", ".join(datetime.strptime(day, "%Y-%m-%d").strftime("%d-%m-%Y") for day in sorted(omitted_days))
		frappe.msgprint(
			f"<b>Role: {role_doc.post_abbrv}</b> ({role_doc.name}) <br><b>Shift:</b> {shift_doc.name}<br><b>Dates:</b> {days}{day_off_ot_warning}",
			_("This action has overfilled the post for the following dates."),
		)
	elif day_off_ot_warning:
		frappe.msgprint(day_off_ot_warning.replace("<br><br><b>Note:</b> ", ""), _("Day Off OT Warning"))

	# Employee / Additional Shift Assignment upkeep stays in Python (neighbour writer).
	if by_employee:
		frappe.enqueue(
			"one_fm.one_fm.page.roster.roster.update_employee_shift",
			employees=list(by_employee.keys()), shift=shift, owner=owner, creation=creation,
		)
	return names if roster_type == "Over-Time" else []


try:
	owner = frappe.session.user
	creation = frappe.utils.now()
	overtime_names = []
	for batch in task_data.get("working_batches") or []:
		overtime_names += write_batch(batch, owner, creation)
	result["overtime_names"] = overtime_names
	# The expanded batches can be thousands of cells; later task logs do not need them.
	result["working_batches"] = None
except frappe.ValidationError as e:
	frappe.throw(str(e))
except Exception as e:
	frappe.log_error(title="Roster - Write Working Schedules", message=frappe.get_traceback())
	frappe.throw(str(e))
''',
}


APPROVAL_MODEL = "Employee Schedule Approval - v1"
SEED = "ES-SCRIPT-TEST-"


def run(script_name, doc=None, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"_": frappe._,
		"doc": doc or frappe._dict(),
		"task_data": task_data,
		"result": result,
		"context_doctype": "Employee Schedule",
		"context_docname": (doc or {}).get("name"),
		"bpmn_id": "test_task",
	}
	exec(SCRIPTS[script_name], namespace)
	return result


def load(script_name):
	"""The functions a script defines, as processa_rules.site_rules sees them (no map step)."""
	namespace = {"frappe": frappe, "_": frappe._, "doc": frappe._dict(), "task_data": {}, "result": {}, "bpmn_id": ""}
	try:
		exec(SCRIPTS[script_name], namespace)
	except frappe.ValidationError:
		# Scripts without a bpmn_id guard refuse an empty request after defining their functions.
		pass
	return namespace


def far_monday(offset=900):
	day = getdate(add_days(today(), offset))
	return add_days(day, (0 - day.weekday()) % 7)


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class RosterScriptCase(FrappeTestCase):
	"""Three active employees and a post with shift, site and project, on far-future dates."""

	def setUp(self):
		self.employees = frappe.get_all(
			"Employee",
			filters={"status": "Active", "relieving_date": ["is", "not set"], "date_of_joining": ["<", "2020-01-01"]},
			pluck="name",
			limit=3,
		)
		self.role = frappe.db.get_value(
			"Operations Role",
			{"shift": ["is", "set"], "site": ["is", "set"], "project": ["is", "set"], "status": "Active"},
			["name", "shift", "site", "project"],
			as_dict=True,
		)
		if len(self.employees) < 3 or not self.role or not frappe.db.get_value("Operations Shift", self.role.shift, "shift_type"):
			self.skipTest("needs three long-serving active employees and an Operations Role on a shift with a Shift Type")
		self.employee, self.other, self.reliever = self.employees
		for employee in self.employees:
			frappe.db.set_value("Employee", employee, {
				"custom_day_off_preference": "", "custom_is_reliever": 0, "custom_is_weekend_reliever": 0,
				"project": self.role.project, "site": self.role.site, "shift": self.role.shift,
			})
		self.day = far_monday()
		self.window = [add_days(self.day, -40), add_days(self.day, 70)]
		if frappe.db.exists("Employee Schedule", {"employee": ["in", self.employees], "date": ["between", self.window]}):
			self.skipTest("the test employees are already rostered in the test window")
		if frappe.db.exists("Leave Application", {"employee": ["in", self.employees], "to_date": [">=", self.window[0]]}):
			self.skipTest("the test employees have leave in the test window")
		mock.patch("frappe.enqueue").start()
		self.msgprint = mock.patch("frappe.msgprint", wraps=frappe.msgprint).start()
		self.addCleanup(mock.patch.stopall)

	def tearDown(self):
		frappe.db.delete("Employee Schedule", {"employee": ["in", self.employees], "date": ["between", self.window]})
		frappe.db.delete("Leave Application", {"name": ["like", SEED + "%"]})

	def messages(self):
		return " ".join(str(c.args[0]) for c in self.msgprint.call_args_list if c.args)

	def seed(self, suffix, employee=None, day=None, roster_type="Basic", availability="Working", **values):
		name = SEED + suffix
		frappe.get_doc({
			"doctype": "Employee Schedule", "name": name, "employee": employee or self.employee,
			"date": day or self.day, "roster_type": roster_type, "employee_availability": availability, **values,
		}).db_insert()
		return name

	def seed_working(self, suffix, employee=None, day=None, roster_type="Basic", shift_hours=None, **values):
		"""A Working row on the test post, with the post's hours for that day unless given."""
		start, end = shift_hours or self.hours(day or self.day)
		return self.seed(suffix, employee, day, roster_type, shift=self.role.shift, operations_role=self.role.name,
			start_datetime=start, end_datetime=end, **values)

	def hours(self, day):
		timing = resolve_shift_timing(frappe.get_doc("Operations Shift", self.role.shift), str(day))
		start = frappe.utils.get_datetime(f"{day} {timing.start_time}")
		end_day = add_days(day, 1) if timing.start_time > timing.end_time else day
		return start, frappe.utils.get_datetime(f"{end_day} {timing.end_time}")

	def leave(self, suffix, employee, from_date, to_date):
		frappe.get_doc({
			"doctype": "Leave Application", "name": SEED + suffix, "employee": employee, "leave_type": "Annual Leave",
			"from_date": from_date, "to_date": to_date, "status": "Approved", "docstatus": 1,
		}).db_insert()
		return SEED + suffix

	def row(self, employee, day, roster_type="Basic"):
		return frappe.db.get_value("Employee Schedule", {"employee": employee, "date": day, "roster_type": roster_type}, "*", as_dict=True)

	def batch(self, employees, ot=False, **extra):
		return {
			"employees": [{"employee": e, "date": str(d)} for e, d in employees],
			"shift": self.role.shift, "operations_role": self.role.name, "otRoster": "true" if ot else "false",
			"start_date": str(employees[0][1]), "keep_days_off": 0, "day_off_ot": 0, **extra,
		}


class TestCheckScheduleStaff(RosterScriptCase):
	def check(self, cells, **kw):
		return run("Roster - Check Schedule Staff", employees=[{"employee": e, "date": str(d)} for e, d in cells],
			shift=self.role.shift, operations_role=self.role.name, otRoster="false", start_date=str(cells[0][1]),
			project_end_date=0, selected_days_only=1, **kw)

	def test_overwriting_the_only_day_off_of_the_month_is_refused(self):
		self.seed("DO", availability="Day Off")
		with self.assertRaises(frappe.ValidationError) as refused:
			self.check([(self.employee, self.day)])
		self.assertIn("will be less than 1", str(refused.exception))

	def test_day_off_preference_links_a_shift_request(self):
		frappe.db.set_value("Employee", self.employee, "custom_day_off_preference", "Day Off")
		with self.assertRaises(frappe.ValidationError) as refused:
			self.check([(self.employee, self.day)], day_off_ot=1)
		self.assertIn("/app/shift-request/new?", str(refused.exception))
		self.assertIn("Day+Off+Overtime", str(refused.exception))

	def test_leave_days_are_skipped_in_selected_days_mode(self):
		self.leave("AL", self.employee, self.day, self.day)
		result = self.check([(self.employee, self.day), (self.employee, add_days(self.day, 1))])
		self.assertEqual(result["working_batches"][0]["employees"], [{"employee": self.employee, "date": str(add_days(self.day, 1))}])


class TestWriteWorkingSchedules(RosterScriptCase):
	def write(self, *batches):
		return run("Roster - Write Working Schedules", working_batches=list(batches))

	def test_a_request_intersecting_the_other_roster_type_is_refused(self):
		self.seed_working("OT", roster_type="Over-Time")
		with self.assertRaises(frappe.ValidationError) as refused:
			self.write(self.batch([(self.employee, self.day)]))
		self.assertIn("intersect with existing schedule", str(refused.exception))
		self.assertIsNone(self.row(self.employee, self.day))

	def test_over_time_needs_a_basic_working_row(self):
		result = self.write(self.batch([(self.employee, self.day)], ot=True))
		self.assertEqual(result["overtime_names"], [])
		self.assertIsNone(self.row(self.employee, self.day, "Over-Time"))
		self.assertIn("no Basic schedule exists", self.messages())

	def test_over_time_overlapping_the_basic_row_is_skipped(self):
		start, end = self.hours(self.day)
		# Starts before the Over-Time and ends inside it: not the containment the intersection check refuses.
		self.seed_working("B", shift_hours=(start - timedelta(hours=2), start + timedelta(minutes=30)))
		result = self.write(self.batch([(self.employee, self.day)], ot=True))
		self.assertEqual(result["overtime_names"], [])
		self.assertIn("overlaps with Basic schedule", self.messages())

	def test_over_time_on_a_basic_day_is_written_and_named_for_the_hold(self):
		start, end = self.hours(self.day)
		self.seed_working("B", shift_hours=(start - timedelta(hours=10), start - timedelta(hours=2)))
		result = self.write(self.batch([(self.employee, self.day)], ot=True))
		self.assertEqual(result["overtime_names"], [f"{self.day}_{self.employee}_Over-Time"])
		self.assertIsNone(result["working_batches"])

	def test_an_overfilled_post_is_written_and_reported(self):
		with mock.patch("frappe.db.count", return_value=0):
			self.write(self.batch([(self.employee, self.day)]))
		self.assertEqual(self.row(self.employee, self.day).employee_availability, "Working")
		self.assertIn("overfilled", " ".join(str(c) for c in self.msgprint.call_args_list))

	def test_an_apostrophe_in_the_employee_name_is_bound_not_spliced(self):
		frappe.db.set_value("Employee", self.employee, "employee_name", "Timothy Kamnong'Ona")
		self.write(self.batch([(self.employee, self.day)]))
		self.assertEqual(self.row(self.employee, self.day).employee_name, "Timothy Kamnong'Ona")

	def test_a_reliever_batch_carries_its_relief_flags(self):
		self.write(self.batch([(self.reliever, self.day)], relief={
			"is_relieving_schedule": 1, "relieving_employee_schedule": "ES-COVERED",
			"is_day_off_reliever": 0, "is_weekend_reliever": 1,
		}))
		row = self.row(self.reliever, self.day)
		self.assertEqual((row.is_relieving_schedule, row.relieving_employee_schedule, row.is_weekend_reliever, row.is_day_off_reliever),
			(1, "ES-COVERED", 1, 0))

	def test_an_ordinary_batch_clears_old_relief_flags(self):
		self.write(self.batch([(self.reliever, self.day)], relief={"is_relieving_schedule": 1, "relieving_employee_schedule": "ES-X", "is_day_off_reliever": 1}))
		self.write(self.batch([(self.reliever, self.day)]))
		row = self.row(self.reliever, self.day)
		self.assertEqual((row.is_relieving_schedule, row.relieving_employee_schedule, row.is_day_off_reliever), (0, None, 0))


class TestWriteDaysOff(RosterScriptCase):
	def day_off(self, cells, **kw):
		task = {"employees": [{"employee": e, "date": str(d)} for e, d in cells], "selected_dates": 1}
		task.update(kw)
		return run("Roster - Write Days Off", **task)

	def days_off(self, employee):
		return sorted(str(d) for d in frappe.get_all("Employee Schedule", filters={
			"employee": employee, "employee_availability": "Day Off", "date": ["between", self.window]}, pluck="date"))

	def test_weekly_repeat_writes_the_chosen_weekdays(self):
		self.day_off([(self.employee, self.day)], selected_dates=0, repeat=1, repeat_freq="Weekly",
			week_days=["Monday", "Wednesday"], repeat_till=str(add_days(self.day, 13)))
		self.assertEqual(self.days_off(self.employee), [str(add_days(self.day, d)) for d in (0, 2, 7, 9)])

	def test_monthly_repeat_keeps_the_day_and_clamps_to_month_end(self):
		month_range = load("Roster - Write Days Off")["month_range"]
		self.assertEqual([str(d) for d in month_range("2026-01-31", "2026-04-30")],
			["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"])
		# The pandas version started one month early when the start is the 1st; past dates are dropped later.
		self.assertEqual([str(d) for d in month_range("2026-01-01", "2026-03-01")],
			["2025-12-01", "2026-01-01", "2026-02-01", "2026-03-01"])

	def test_a_weekend_only_reliever_is_refused_on_a_thursday(self):
		frappe.db.set_value("Employee", self.reliever, "custom_is_weekend_reliever", 1)
		with self.assertRaises(frappe.ValidationError) as refused:
			self.day_off([(self.employee, add_days(self.day, 3))], selected_reliever=self.reliever)
		self.assertIn("Weekend Relievers", str(refused.exception))
		self.assertEqual(self.days_off(self.employee), [])

	def test_a_reliever_without_a_day_off_in_the_month_is_refused(self):
		self.seed_working("COVER")
		with self.assertRaises(frappe.ValidationError) as refused:
			self.day_off([(self.employee, self.day)], selected_reliever=self.reliever)
		self.assertIn("total scheduled day off for this full calender month is 0", str(refused.exception))

	def test_the_reliever_batch_covers_the_post_with_weekend_relief_on_a_friday(self):
		friday = add_days(self.day, 4)
		covered = self.seed_working("COVER", day=friday)
		self.seed("RDO", employee=self.reliever, day=friday, availability="Day Off")
		result = self.day_off([(self.employee, friday)], selected_reliever=self.reliever)
		batch = result["working_batches"][0]
		self.assertEqual(batch["employees"], [{"employee": self.reliever, "date": str(friday)}])
		self.assertEqual(batch["relief"], {"is_relieving_schedule": 1, "relieving_employee_schedule": covered,
			"is_day_off_reliever": 0, "is_weekend_reliever": 1})
		self.assertTrue(result["has_reliever_batches"])

	def test_a_day_off_clears_day_off_ot_later_in_the_month(self):
		day = add_days(get_first_day(add_days(self.day, 31)), 1)
		flagged = self.seed("FLAG", day=add_days(day, 3), day_off_ot=1)
		self.day_off([(self.employee, day)])
		self.assertEqual(frappe.db.get_value("Employee Schedule", flagged, "day_off_ot"), 0)
		self.assertIn(str(day), self.days_off(self.employee))

	def test_client_day_off_warns_while_the_monthly_quota_is_unused(self):
		frappe.db.set_value("Employee", self.employee, {"day_off_category": "Monthly", "number_of_days_off": 2})
		load("Roster - Write Days Off")["warn_client_day_off"](self.employee, str(self.day))
		self.assertIn("calendar month has not been utilized fully", self.messages())

	def test_client_day_off_is_quiet_once_the_weekly_quota_is_used(self):
		frappe.db.set_value("Employee", self.employee, {"day_off_category": "Weekly", "number_of_days_off": 1})
		self.seed("DO", availability="Day Off")
		load("Roster - Write Days Off")["warn_client_day_off"](self.employee, str(self.day))
		self.assertNotIn("utilized fully", self.messages())


class TestRemoveSchedules(RosterScriptCase):
	def test_removing_basic_removes_over_time_too(self):
		self.seed("B")
		self.seed("OT", roster_type="Over-Time")
		run("Roster - Remove Schedules", employees=[{"employee": self.employee, "date": str(self.day)}],
			roster_type="Basic", start_date=str(self.day))
		self.assertIsNone(self.row(self.employee, self.day))
		self.assertIsNone(self.row(self.employee, self.day, "Over-Time"))

	def test_never_end_removes_everything_from_the_start_date(self):
		for offset in (-1, 0, 30):
			self.seed(f"B{offset}", day=add_days(self.day, offset))
		run("Roster - Remove Schedules", employees=[{"employee": self.employee, "date": str(self.day)}],
			roster_type="Basic", start_date=str(self.day), never_end=1)
		self.assertIsNotNone(self.row(self.employee, add_days(self.day, -1)))
		self.assertIsNone(self.row(self.employee, self.day))
		self.assertIsNone(self.row(self.employee, add_days(self.day, 30)))


class TestAssignAnnualLeaveReliever(RosterScriptCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Employee", self.employee, "custom_operations_role_allocation", self.role.name)
		frappe.db.set_value("Employee", self.reliever, "shift_working", 1)
		self.to_day = add_days(self.day, 2)
		self.leave_name = self.leave("ALR", self.employee, self.day, self.to_day)

	def assign(self, **kw):
		return run("Roster - Assign Annual Leave Reliever", employee=self.employee, reliever=self.reliever,
			leave_application=self.leave_name, from_date=str(self.day), to_date=str(self.to_day), **kw)

	def test_reliever_overtime_stops_the_request_until_confirmed(self):
		overtime = self.seed("OT", employee=self.reliever, roster_type="Over-Time", workflow_state="Active")
		result = self.assign()
		self.assertIn("Confirm to cancel it", result["overtime_conflict"])
		self.assertTrue(frappe.db.exists("Employee Schedule", overtime))
		self.assertIsNone(self.row(self.reliever, self.day))

		result = self.assign(cancel_overtime=1)
		self.assertFalse(frappe.db.exists("Employee Schedule", overtime))
		self.assertEqual(result["al_relief"]["deleted_overtime"], [overtime])
		self.assertEqual(len(result["al_relief"]["schedules"]), 3)
		self.assertEqual(self.row(self.reliever, self.day).is_annual_leave_reliever, 1)

	def test_the_dialog_rules_run_through_site_rules(self):
		leave, post = load("Roster - Assign Annual Leave Reliever")["check_al_relief"](self.employee, str(self.day), str(self.to_day))
		self.assertEqual(leave.name, self.leave_name)
		self.assertEqual(post.custom_operations_role_allocation, self.role.name)


class TestHoldDoubleShifts(RosterScriptCase):
	def test_a_rejected_double_shift_is_requested_again_once(self):
		self.seed("B")
		overtime = self.seed("OT", roster_type="Over-Time", workflow_state="Rejected")
		with mock.patch("processa.processa_engine.instances.starting.start_process") as start:
			result = run("Employee Schedule - Hold Double Shifts", overtime_names=[overtime])
		self.assertEqual(result["held_names"], [overtime])
		self.assertEqual(frappe.db.get_value("Employee Schedule", overtime, "workflow_state"), "Pending DSOT Approval")
		start.assert_called_once_with(APPROVAL_MODEL, "Employee Schedule", overtime)

		# Rejected again while its first approval instance is still waiting: no second instance.
		frappe.db.set_value("Employee Schedule", overtime, "workflow_state", "Rejected")
		frappe.get_doc({
			"doctype": "BPMN Process Instance", "name": SEED + "INSTANCE", "process_model": APPROVAL_MODEL,
			"context_doctype": "Employee Schedule", "context_docname": overtime, "status": "Active",
		}).db_insert()
		self.addCleanup(frappe.db.delete, "BPMN Process Instance", SEED + "INSTANCE")
		with mock.patch("processa.processa_engine.instances.starting.start_process") as start:
			run("Employee Schedule - Hold Double Shifts", overtime_names=[overtime])
		start.assert_not_called()

	def test_over_time_without_a_basic_working_row_is_not_held(self):
		overtime = self.seed("OT", roster_type="Over-Time")
		with mock.patch("processa.processa_engine.instances.starting.start_process") as start:
			result = run("Employee Schedule - Hold Double Shifts", overtime_names=[overtime])
		self.assertEqual(result["held_names"], [])
		start.assert_not_called()

	def test_is_double_shift_is_what_set_dsot_state_asks(self):
		self.seed("B")
		is_double_shift = load("Employee Schedule - Hold Double Shifts")["is_double_shift"]
		self.assertTrue(is_double_shift(self.employee, self.day))
		self.assertFalse(is_double_shift(self.other, self.day))


class TestSendDsotOutcome(RosterScriptCase):
	def test_one_email_once_the_last_row_of_the_request_is_decided(self):
		first = self.seed("R1", roster_type="Over-Time", workflow_state="Active", dsot_request="REQ-TEST")
		second = self.seed("R2", day=add_days(self.day, 1), roster_type="Over-Time", workflow_state="Pending DSOT Approval", dsot_request="REQ-TEST")
		target = "one_fm.operations.doctype.employee_schedule.dsot_notification.send_outcome_email"
		with mock.patch(target) as send:
			self.assertFalse(run("Employee Schedule - Send DSOT Outcome", frappe._dict(name=first, dsot_request="REQ-TEST"))["dsot_outcome_sent"])
			send.assert_not_called()
			frappe.db.set_value("Employee Schedule", second, "workflow_state", "Rejected")
			self.assertTrue(run("Employee Schedule - Send DSOT Outcome", frappe._dict(name=second, dsot_request="REQ-TEST"))["dsot_outcome_sent"])
		send.assert_called_once()
		self.assertEqual(len(send.call_args.kwargs["decided"]), 2)
