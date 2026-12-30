# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from frappe import _
from frappe.utils import cstr, add_days, getdate, get_last_day
from frappe.query_builder.functions import Coalesce
from one_fm.operations.doctype.operations_shift.operations_shift import resolve_shift_timing

# WI-002283: the state a second, overtime schedule waits in while somebody decides
# whether the employee may work twice that day. Approving lands on Active rather than a
# state of its own: only an Active schedule is picked up for a Shift Assignment, and only
# an Active one can later be suspended.
PENDING_DSOT = "Pending DSOT Approval"
DSOT_REJECTED = "Rejected"
ACTIVE = "Active"

# The Roster Type the field actually offers. The story writes "Overtime"; the option is
# "Over-Time", and a rule keyed on the wrong spelling silently never fires.
OVERTIME = "Over-Time"
BASIC = "Basic"

# A double shift means working twice. A Day Off, or a day of sick or annual leave, is not
# a first shift - and Day Off OT is a flow of its own that deliberately does not go
# through an approval gate.
WORKING = "Working"

# WI-002437: the two states an Employee Schedule is in when it is not a shift anybody is
# working. A double shift waiting on the DSOT Approver is not one yet, and a rejected one
# never will be - the hours are gone, whether it was refused outright or nobody answered
# before the shift ended.
#
# Only the DSOT flow reaches either: the workflow's Rejected state has one way in, from
# Pending DSOT Approval, so the suspension flow this shares a workflow with is untouched.
#
# The Roster Matrix hides only Rejected (employee_map.HIDDEN_FROM_ROSTER) and draws
# Pending DSOT Approval in its own colour.
NOT_A_WORKED_SHIFT = (PENDING_DSOT, DSOT_REJECTED)

# The Server Script of the Employee Schedule Generator map that holds the double-shift rule.
HOLD_DOUBLE_SHIFTS_SCRIPT = "Employee Schedule - Hold Double Shifts"


def has_workflow_state_column() -> bool:
	"""Does this site have the workflow_state column yet?

	It is a Custom Field the Employee Schedule workflow creates, not a field this app
	ships, so a site where that workflow has not been installed has no such column -
	and filtering on it would fail the whole query rather than narrow it.
	"""
	return "workflow_state" in frappe.db.get_table_columns("Employee Schedule")


def worked_shift_filters() -> dict:
	"""Keep unworked shifts out of an ORM query (WI-002437).

	Empty where the column is not there yet, which leaves the caller's query exactly as
	it was - the same thing the Roster Matrix does.

	Frappe writes "not in" as ifnull(column, '') not in (...), so a schedule carrying no
	state at all still counts as worked. That matters: the roster writes its rows with a
	raw INSERT that does not list workflow_state, so a fresh Basic row genuinely has none,
	and a plain SQL NOT IN would drop every one of them.
	"""
	if not has_workflow_state_column():
		return {}

	return {"workflow_state": ["not in", list(NOT_A_WORKED_SHIFT)]}


def worked_shift_criterion(employee_schedule):
	"""The same rule as a Query Builder criterion, or None where it does not apply.

	Coalesce rather than a bare NOT IN for the reason above - the Query Builder writes
	raw SQL, where NULL NOT IN (...) is NULL and the row is dropped.
	"""
	if not has_workflow_state_column():
		return None

	return Coalesce(employee_schedule.workflow_state, "").notin(list(NOT_A_WORKED_SHIFT))


def worked_shift_sql(alias: str = "es") -> str:
	"""The same rule as a SQL fragment for a raw query, on the given table alias.

	"1 = 1" where the column is not there yet, so the caller can splice it in
	unconditionally. The states are this module's own constants, not anything a user
	supplies.
	"""
	if not has_workflow_state_column():
		return "1 = 1"

	states = ", ".join(f"'{state}'" for state in NOT_A_WORKED_SHIFT)

	return f"ifnull({alias}.workflow_state, '') not in ({states})"


class EmployeeSchedule(Document):
	def before_save(self):
		"""Enforce read-only for non-System Managers"""
		if not self.is_new():
			# Processa map steps (roster actions, approvals) write as the acting user.
			if frappe.flags.get("bpmn_engine_action"):
				return

			# Allow programmatic updates (ignore_permissions=True)
			if frappe.flags.in_patch or frappe.flags.in_install or frappe.flags.in_migrate:
				return
			
			# Allow if ignore_permissions is set (background jobs / programmatic updates)
			if getattr(self.flags, "ignore_permissions", False):
				return
			
			# The On the Job Training process map maintains the trainee's schedules as the
			# Supervisor or Project Manager acting on that OJT.
			if self._is_ojt_schedule_update():
				return

			# WI-005050: and the Client Event process map, which rewrites the employee's
			# schedule for the days of the event as the Supervisor acting on that
			# Event Staff record.
			if self._is_event_staff_schedule_update():
				return

			# Check if user has System Manager role
			if frappe.session.user != "Administrator" and "System Manager" not in frappe.get_roles():
				frappe.throw(_("Only System Managers can edit Employee Schedule records directly. Please use the appropriate tools (Roster, OJT, Client Event, etc.) to make schedule changes."))

	def _is_ojt_schedule_update(self) -> bool:
		return bool(
			self.on_the_job_training
			and frappe.has_permission("On the Job Training", "write", self.on_the_job_training)
		)

	def _is_event_staff_schedule_update(self) -> bool:
		"""WI-005050: is this save the Client Event process map writing an event schedule?

		The "Create Event Staff Schedules" script task runs as the Supervisor who submits
		the Event Staff record, so it reaches this guard as an ordinary user and - when
		the employee is already scheduled that day - updates the existing schedule rather
		than inserting one.

		The exemption is granted on the Event Staff record rather than on the two fields
		the caller happens to have set: the record must name this employee, cover this
		date, and be one the user may write. Somebody ticking Is Event Schedule by hand
		gains nothing.
		"""
		if not (self.get("is_event_schedule") and self.get("event_staff")):
			return False

		event_staff = frappe.db.get_value(
			"Event Staff",
			self.event_staff,
			["employee", "start_date", "end_date"],
			as_dict=True,
		)
		if not event_staff or event_staff.get("employee") != self.employee:
			return False

		if not (event_staff.get("start_date") and event_staff.get("end_date") and self.date):
			return False

		if not getdate(event_staff.start_date) <= getdate(self.date) <= getdate(event_staff.end_date):
			return False

		return bool(frappe.has_permission("Event Staff", "write", self.event_staff))
	def handle_suspension_workflow(self):
		"""WI-001694: apply the suspension workflow side-effects.

		Approve (Pending Suspension -> Suspended): block past dates, else set
		Employee Availability to Suspended. Reject (-> Active) leaves availability
		unchanged. Employee Availability is untouched while Pending Suspension.
		"""
		if self.is_new():
			return
		prev_state = frappe.db.get_value("Employee Schedule", self.name, "workflow_state")
		if prev_state == self.get("workflow_state"):
			return
		if prev_state == "Pending Suspension" and self.workflow_state == "Suspended":
			if getdate(self.date) < getdate():
				frappe.throw(_("Suspensions cannot be approved for past dates. It can be rejected."))
			self.employee_availability = "Suspended"

	def before_insert(self):
		if frappe.db.exists("Employee Schedule", {"employee": self.employee, "date": self.date, "roster_type" : self.roster_type}):
			frappe.throw(_("Employee Schedule already scheduled for {employee} on {date}.".format(employee=self.employee_name, date=cstr(self.date))))

		# validate employee is active
		if not frappe.db.exists("Employee", {'status':'Active', 'name':self.employee}):
			frappe.throw(f"{self.employee} - {self.employee_name} is not active and cannot be scheduled.")

	def after_insert(self):
		self.set_dsot_state()

	def on_update(self):
		previous_doc =  self.get_doc_before_save()
		if previous_doc and previous_doc.employee_availability != "Day Off" and self.employee_availability == "Day Off":
			start_date = self.date
			end_date = get_last_day(start_date)
			employee_schedule = frappe.get_value("Employee Schedule",
				{
					"employee": self.employee,
					"day_off_ot": 1,
					"date": ["between", [start_date, end_date]],
				},
				["name"], as_dict=True
			)
			if employee_schedule:
				frappe.db.set_value("Employee Schedule", employee_schedule.name, "day_off_ot", 0)

	def set_dsot_state(self):
		"""Hold an Over-Time schedule inserted through the ORM when the Hold Double Shifts
		script says it is a double shift. The roster's bulk writes are held by the map itself.

		Written after the insert: a new document may not carry a workflow state other than the
		first one. The approval map starts On Update from the state written here.
		"""
		if self.roster_type != OVERTIME or self.get("workflow_state") == PENDING_DSOT:
			return

		from one_fm.one_fm.processa_rules import site_rules

		rules = site_rules(HOLD_DOUBLE_SHIFTS_SCRIPT)
		if not rules:
			frappe.throw(_("Server Script {0} is missing. Import the Employee Schedule Generator process.").format(HOLD_DOUBLE_SHIFTS_SCRIPT))
		if not rules["is_double_shift"](self.employee, self.date, self.name):
			return

		self.db_set(
			{"workflow_state": PENDING_DSOT, "dsot_request": self.name}, update_modified=False
		)

	def validate(self):
		self.handle_suspension_workflow()

		# Clear stale Client Event linkage whenever this row is no longer a Client
		# Event but still carries a Client Event marker. A Client Event schedule
		# (set by Event Staff) has employee_availability "Client Event",
		# is_event_schedule=1, client_event set and reference_doctype "Event Staff".
		# When it is changed to anything else (Day Off, Client Day Off, Working, ...)
		# those markers are stale and, if left, keep the attendance job treating the
		# row as an event. The Desk roster page and mobile/flutter dayoff paths write
		# via direct SQL and bypass this controller, so this also self-heals rows
		# those paths already left with a stale link.
		#
		# Only the Event Staff reference is cleared here — OJT and Shift Request also
		# use reference_doctype/reference_docname on non-event rows and must survive.
		if self.employee_availability != "Client Event" and (self.is_event_schedule or self.client_event):
			self.is_event_schedule = 0
			self.client_event = ""
			self.event_staff = ""
			self.event_location = ""
			if self.reference_doctype == "Event Staff":
				self.reference_doctype = ""
				self.reference_docname = ""

		self.validate_ojt_change()
		if self.is_annual_leave_reliever and not self.leave_application:
			frappe.throw(_("Leave Application is required for an Annual Leave Reliever schedule."))
		self.validate_leave_application()
		self.validate_relieving_date()
		self.apply_shift_timing_override()
		if self.employee_availability=='Working' and self.shift_type and self.date:
			start_time, end_time = frappe.db.get_value("Shift Type", self.shift_type, ['start_time', 'end_time'])
			end_date = self.date
			if start_time > end_time:
				end_date = add_days(end_date, 1)
			self.start_datetime = f"{self.date} {start_time}"
			self.end_datetime = f"{end_date} {end_time}"

		# clear record if Day Off or Suspended
		if self.employee_availability in ['Day Off', 'Suspended']:
			self.operations_role = ''
			self.post_abbrv = ''
			self.site = ''
			self.shift = ''
			self.shift_type = ''
			self.start_datetime = ''
			self.end_datetime = ''

	def apply_shift_timing_override(self):
		"""Take the Shift Type the post resolves to on this row's date (WI-001832).

		The start and end datetimes below are derived from shift_type, so getting the type
		right here is what makes a Friday schedule carry Friday's hours. Placed in the
		controller rather than in each creator because schedules are opened from a dozen
		places - the Desk roster, the mobile and flutter roster APIs, Request Employee
		Schedule, OJT, Client Event - and only a choke point catches all of them.

		Applied unconditionally rather than only to rows that look untouched. `shift_type` is
		read-only and declared `fetch_from: shift.shift_type` with no `fetch_if_empty`, so
		Frappe already overwrites whatever a caller passed with the post's default before
		validate runs. The field has always been a mirror of the post's Shift Type; this makes
		it a mirror of the post's Shift Type *for that date*, which is the same contract.
		"""
		if not (self.shift and self.date) or self.employee_availability != 'Working':
			return

		operations_shift = frappe.get_cached_doc("Operations Shift", self.shift)
		if not operations_shift.shift_timing_override_required:
			return

		timing = resolve_shift_timing(operations_shift, self.date)
		if timing.shift_type:
			self.shift_type = timing.shift_type

	def validate_leave_application(self):
		if self.employee and self.date:
			leave_application = frappe.db.exists("Leave Application", {
				"employee": self.employee,
				"status": "Approved",
				"leave_type": "Annual Leave",
				"docstatus": 1,
				"from_date": ["<=", self.date],
				"to_date": [">=", self.date],
			})
			if leave_application:
				frappe.throw(_("You can't add employee schedule for this date because employee {0} has an approved leave application for {1}").format(self.employee, self.date))

	def validate_relieving_date(self):
		if self.employee and self.date:
			relieving_date = frappe.db.get_value("Employee", self.employee, "relieving_date")
			if relieving_date and getdate(self.date) > getdate(relieving_date):
				frappe.throw(_("Employee {0} is expected to leave on {1}, so cannot be scheduled for {2}").format(self.employee, relieving_date, self.date))

	def validate_ojt_change(self):
		if not self.is_new() and self.on_the_job_training and self.employee_availability == "Working":
			old_doc = self.get_doc_before_save()
			if old_doc and old_doc.employee_availability == "On-the-job Training":
				frappe.throw(_("Cannot change availability to 'Working' while an OJT record is linked. To change to 'Working', please delete this schedule and create a new one through Roster."))

@frappe.whitelist()
def get_operations_posts(doctype, txt, searchfield, start, page_len, filters):
	frappe.has_permission("Employee Schedule", "read", throw=True)
	shift = cstr(filters.get("shift"))
	if not shift:
		return []
	return frappe.get_all("Operations Post", filters={"site_shift": shift}, fields=["name"], as_list=True)
