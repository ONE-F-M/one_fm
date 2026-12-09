# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script the Initiate Roster Post Action Scheduler process runs on its daily timer.

The script lives on the site and moves between sites with the process export, so its body is
mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted from the
reviewed one. The body replaces the removed roster_post_actions.create_roster_post_actions.
"""

from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.operations.doctype.employee_schedule.employee_schedule import (
	DSOT_REJECTED,
	PENDING_DSOT,
	has_workflow_state_column,
)

SCRIPT = "Create Roster Post Actions"

SCRIPTS = {
	SCRIPT: r"""# Daily at 06:15: one Roster Post Actions record per operations role and shift whose posts are not filled
# or are over-filled, for two periods: tomorrow to the end of this month, and the whole of next month.
# A post counts when its Post Schedule is Planned and its shift, site, post, role and project are active,
# and the project has a contract item for the role's sale item that is a Post Schedule, or a Manpower item
# whose daily operation we handle. An employee counts when the Employee Schedule is Working, is a worked
# shift (not Pending DSOT Approval or Rejected), is not On-the-job Training, the employee is not
# "Not Returned from Leave" and has no submitted On Leave attendance that day.
# Per date: posts above employees is "not filled", employees above posts is "over filled".
# repeat_count carries on from yesterday's record for the same role, shift and period.
# A shift that is not active is skipped. A record that fails (for example a shift with no shift supervisor)
# is logged and the run carries on. The Lifecycle map sets the status.
# The timer sweep stops after 5 minutes and this run takes 5-9 minutes on production, so the map pass only
# queues this script on the long queue. The queued pass has in_background set and does the work.
if not task_data.get("in_background"):
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=3600,
		job_id="Create Roster Post Actions",
		deduplicate=True,
		script_name="Create Roster Post Actions",
	)
	result["queued"] = True
else:
	from one_fm.operations.doctype.employee_schedule.employee_schedule import NOT_A_WORKED_SHIFT

	getdate = frappe.utils.getdate
	add_days = frappe.utils.add_days
	nowdate = frappe.utils.nowdate
	get_first_day = frappe.utils.get_first_day
	get_last_day = frappe.utils.get_last_day

	PostSchedule = frappe.qb.DocType("Post Schedule")
	EmployeeSchedule = frappe.qb.DocType("Employee Schedule")
	OperationsShift = frappe.qb.DocType("Operations Shift")
	OperationsSite = frappe.qb.DocType("Operations Site")
	OperationsPost = frappe.qb.DocType("Operations Post")
	OperationsRole = frappe.qb.DocType("Operations Role")
	OperationsShiftSupervisor = frappe.qb.DocType("Operations Shift Supervisor")
	Project = frappe.qb.DocType("Project")
	Employee = frappe.qb.DocType("Employee")
	Attendance = frappe.qb.DocType("Attendance")
	Contracts = frappe.qb.DocType("Contracts")
	ContractItem = frappe.qb.DocType("Contract Items Operation")

	# (project, item_code) pairs that a contract covers for daily operations.
	covered = {
		(row.project, row.item_code)
		for row in (
			frappe.qb.from_(Contracts)
			.join(ContractItem).on(ContractItem.parent == Contracts.name)
			.select(Contracts.project, ContractItem.item_code)
			.where(
				(ContractItem.service_type == "Post Schedule")
				| ((ContractItem.is_daily_operation_handled_by_us == "Yes") & (ContractItem.service_type == "Manpower"))
			)
		).run(as_dict=True)
		# SQL never matched an empty project or item, so neither does this set.
		if row.project and row.item_code
	}

	# Shift details: site, project, the first shift supervisor and the site supervisor.
	first_supervisor = {}
	for row in (
		frappe.qb.from_(OperationsShiftSupervisor)
		.select(OperationsShiftSupervisor.parent, OperationsShiftSupervisor.supervisor)
		.orderby(OperationsShiftSupervisor.idx)
	).run(as_dict=True):
		first_supervisor.setdefault(row.parent, row.supervisor)
	operations_shifts_info = {}
	for row in (
		frappe.qb.from_(OperationsShift)
		.left_join(OperationsSite).on(OperationsSite.name == OperationsShift.site)
		.select(OperationsShift.name, OperationsShift.site, OperationsShift.project, OperationsSite.site_supervisor)
		.where(OperationsShift.status == "Active")
	).run(as_dict=True):
		operations_shifts_info[row.name] = {
			"site": row.site,
			"project": row.project,
			"shift_supervisor": first_supervisor.get(row.name),
			"site_supervisor": row.site_supervisor,
		}

	today = getdate()
	tomorrow = add_days(today, 1)
	next_month = frappe.utils.add_months(tomorrow, 1)
	periods = [
		(tomorrow, get_last_day(tomorrow)),
		(get_first_day(next_month), get_last_day(next_month)),
	]

	created = 0
	failed = 0
	for start_date, end_date in periods:
		post_schedules = [
			row
			for row in (
				frappe.qb.from_(PostSchedule)
				.join(OperationsShift).on(PostSchedule.shift == OperationsShift.name)
				.join(OperationsSite).on(PostSchedule.site == OperationsSite.name)
				.join(OperationsPost).on(PostSchedule.post == OperationsPost.name)
				.join(OperationsRole).on(PostSchedule.operations_role == OperationsRole.name)
				.join(Project).on(OperationsRole.project == Project.name)
				.select(PostSchedule.date, PostSchedule.shift, PostSchedule.operations_role, Project.name.as_("project"), OperationsRole.sale_item)
				.where(
					(PostSchedule.post_status == "Planned")
					& (OperationsShift.status == "Active")
					& (OperationsSite.status == "Active")
					& (OperationsPost.status == "Active")
					& (OperationsRole.status == "Active")
					& (Project.is_active == "Yes")
					& (PostSchedule.date.between(start_date, end_date))
				)
			).run(as_dict=True)
			if (row.project, row.sale_item) in covered
		]

		employee_schedules = [
			row
			for row in (
				frappe.qb.from_(EmployeeSchedule)
				.join(OperationsRole).on(EmployeeSchedule.operations_role == OperationsRole.name)
				.join(Project).on(OperationsRole.project == Project.name)
				.join(Employee).on(EmployeeSchedule.employee == Employee.name)
				.select(EmployeeSchedule.date, EmployeeSchedule.shift, EmployeeSchedule.operations_role, EmployeeSchedule.employee, Project.name.as_("project"), OperationsRole.sale_item)
				.where(
					(EmployeeSchedule.employee_availability == "Working")
					# A schedule with no state at all is a worked shift.
					& (frappe.qb.functions("IFNULL", EmployeeSchedule.workflow_state, "").notin(list(NOT_A_WORKED_SHIFT)))
					& (Employee.status != "Not Returned from Leave")
					& (EmployeeSchedule.date.between(start_date, end_date))
					& (EmployeeSchedule.on_the_job_training.isnull() | (EmployeeSchedule.on_the_job_training == ""))
				)
			).run(as_dict=True)
			if (row.project, row.sale_item) in covered
		]

		on_leave = {
			(row.employee, row.attendance_date)
			for row in (
				frappe.qb.from_(Attendance)
				.select(Attendance.employee, Attendance.attendance_date)
				.where(
					(Attendance.attendance_date.between(start_date, end_date))
					& (Attendance.status == "On Leave")
					& (Attendance.docstatus == 1)
				)
			).run(as_dict=True)
		}

		post_counts = {}
		for row in post_schedules:
			key = (row.date, row.operations_role, row.shift)
			post_counts[key] = post_counts.get(key, 0) + 1
		employee_counts = {}
		for row in employee_schedules:
			if (row.employee, row.date) in on_leave:
				continue
			key = (row.date, row.operations_role, row.shift)
			employee_counts[key] = employee_counts.get(key, 0) + 1

		# Keyed by (operations_role, shift).
		actions = {}
		for (date, role, shift), post_count in post_counts.items():
			employee_count = employee_counts.get((date, role, shift), 0)
			if post_count > employee_count:
				actions.setdefault((role, shift), {"not_filled": [], "over_filled": []})["not_filled"].append(
					{"date": date, "quantity": post_count - employee_count}
				)
		for (date, role, shift), employee_count in employee_counts.items():
			post_count = post_counts.get((date, role, shift), 0)
			if employee_count > post_count:
				actions.setdefault((role, shift), {"not_filled": [], "over_filled": []})["over_filled"].append(
					{"date": date, "quantity": employee_count - post_count}
				)

		# This month's record started yesterday; next month's always starts on the 1st.
		if getdate(start_date).month == getdate(nowdate()).month and getdate(start_date).year == getdate(nowdate()).year:
			previous_start = add_days(start_date, -1)
		else:
			previous_start = get_first_day(start_date)

		for (role, shift), data in actions.items():
			shift_details = operations_shifts_info.get(shift)
			# Schedules on a shift that is not active get no record.
			if not shift_details:
				continue
			try:
				yesterday_repeat_count = frappe.db.get_value(
					"Roster Post Actions",
					{
						"start_date": previous_start,
						"operations_role": role,
						"operations_shift": shift,
						"creation": ["between", [add_days(nowdate(), -1), nowdate()]],
					},
					"repeat_count",
				)
				frappe.get_doc({
					"doctype": "Roster Post Actions",
					"start_date": start_date,
					"end_date": end_date,
					"repeat_count": (yesterday_repeat_count or 0) + 1,
					"supervisor": shift_details["shift_supervisor"],
					"site_supervisor": shift_details["site_supervisor"],
					"operations_role": role,
					"operations_shift": shift,
					"operations_site": shift_details["site"],
					"project": shift_details["project"],
					"operations_roles_not_filled": data["not_filled"],
					"operations_roles_over_filled": data["over_filled"],
				}).insert()
				created += 1
			except Exception:
				frappe.log_error(message=frappe.get_traceback(), title="Error while creating roster post actions")
				failed += 1

		frappe.db.commit()

	result["actions_created"] = created
	result["errors"] = failed
""",
}

PREFIX = "_T-RPA-"
PROJECT = PREFIX + "PROJECT"
SITE = PREFIX + "SITE"
SHIFT = PREFIX + "SHIFT"
SHIFT_NO_SUPERVISOR = PREFIX + "SHIFT-NOSUP"
SHIFT_INACTIVE = PREFIX + "SHIFT-OFF"
POST = PREFIX + "POST"
ROLE = PREFIX + "ROLE"
ROLE_NO_CONTRACT = PREFIX + "ROLE-NC"
ITEM = PREFIX + "ITEM"
# The run's today: period 1 is 2099-01-15 to 2099-01-31, period 2 is February 2099.
TODAY = date(2099, 1, 14)
DAY = date(2099, 1, 20)


def run(**task_data):
	"""Run the script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": frappe._dict(),
		"task_data": task_data,
		"result": result,
		"context_doctype": None,
		"context_docname": None,
		"bpmn_id": "test",
	}
	exec(SCRIPTS[SCRIPT], namespace)
	return result


def insert(values):
	"""Write a row without validation or link checks; the test rolls it back."""
	frappe.get_doc(values).db_insert()


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestScriptQueuesItself(FrappeTestCase):
	def test_map_pass_only_queues_the_script_on_the_long_queue(self):
		with patch("frappe.enqueue") as enqueue, patch("frappe.get_doc") as get_doc:
			result = run()
		enqueue.assert_called_once_with(
			"one_fm.grd.processa.run_server_script_in_background",
			queue="long",
			timeout=3600,
			job_id=SCRIPT,
			deduplicate=True,
			script_name=SCRIPT,
		)
		get_doc.assert_not_called()
		self.assertEqual(result, {"queued": True})


class TestCreateRosterPostActions(FrappeTestCase):
	"""Runs the queued pass against post and employee schedules written in 2099, where no real
	roster rows exist, on a project, site, shifts and roles made for the test."""

	def setUp(self):
		# Rows are written per test; roll them back after each one, not only at class end.
		self.addCleanup(frappe.db.rollback)
		if not has_workflow_state_column():
			self.skipTest("run bench migrate - the Employee Schedule workflow is not installed")
		self.employees = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name", limit=3)
		if len(self.employees) < 3:
			self.skipTest("needs three active employees")
		self.supervisor = self.employees[0]
		self.counter = 0

		insert({"doctype": "Project", "name": PROJECT, "project_name": PROJECT, "is_active": "Yes"})
		insert({"doctype": "Operations Site", "name": SITE, "site_name": SITE, "status": "Active", "site_supervisor": self.supervisor})
		for name, status in ((SHIFT, "Active"), (SHIFT_NO_SUPERVISOR, "Active"), (SHIFT_INACTIVE, "Inactive")):
			insert({"doctype": "Operations Shift", "name": name, "status": status, "site": SITE, "project": PROJECT})
		for shift in (SHIFT, SHIFT_INACTIVE):
			insert({
				"doctype": "Operations Shift Supervisor", "parent": shift, "parenttype": "Operations Shift",
				"parentfield": "shift_supervisor", "idx": 1, "supervisor": self.supervisor,
			})
		insert({"doctype": "Operations Post", "name": POST, "status": "Active"})
		for name, item in ((ROLE, ITEM), (ROLE_NO_CONTRACT, PREFIX + "ITEM-NC")):
			insert({"doctype": "Operations Role", "name": name, "status": "Active", "project": PROJECT, "sale_item": item, "shift": SHIFT})
		insert({"doctype": "Contracts", "name": PREFIX + "CONTRACT", "project": PROJECT})
		insert({
			"doctype": "Contract Items Operation", "parent": PREFIX + "CONTRACT", "parenttype": "Contracts",
			"parentfield": "contract_items_operation", "idx": 1, "item_code": ITEM, "service_type": "Post Schedule",
		})

	def next_name(self, kind):
		self.counter += 1
		return f"{PREFIX}{kind}-{self.counter}"

	def posts(self, count, day=DAY, shift=SHIFT, role=ROLE):
		for _ in range(count):
			insert({
				"doctype": "Post Schedule", "name": self.next_name("PS"), "date": day, "shift": shift,
				"site": SITE, "post": POST, "operations_role": role, "post_status": "Planned",
			})

	def schedules(self, employees, day=DAY, shift=SHIFT, role=ROLE, **values):
		for employee in employees:
			insert({
				"doctype": "Employee Schedule", "name": self.next_name("ES"), "employee": employee, "date": day,
				"shift": shift, "operations_role": role, "employee_availability": "Working", "roster_type": "Basic",
				**values,
			})

	def run_script(self, errors=0):
		real_getdate = frappe.utils.getdate

		def fixed_getdate(*args, **kwargs):
			return TODAY if not args and not kwargs else real_getdate(*args, **kwargs)

		with patch("frappe.utils.getdate", side_effect=fixed_getdate), patch(
			"frappe.utils.nowdate", return_value=str(TODAY)
		), patch("frappe.db.commit"), patch("frappe.log_error") as log_error:
			self.result = run(in_background=True)
		self.log_error = log_error
		self.assertEqual(self.result["errors"], errors, msg=log_error.call_args)
		names = frappe.get_all(
			"Roster Post Actions",
			filters={"project": PROJECT, "start_date": [">=", "2099-01-15"]},
			pluck="name",
			order_by="start_date",
		)
		return [frappe.get_doc("Roster Post Actions", name) for name in names]

	def not_filled(self, action):
		return [(str(row.date), row.quantity) for row in action.operations_roles_not_filled]

	def over_filled(self, action):
		return [(str(row.date), row.quantity) for row in action.operations_roles_over_filled]

	def test_a_pending_or_rejected_double_shift_does_not_fill_a_post(self):
		self.posts(2)
		self.schedules(self.employees[:1], workflow_state=PENDING_DSOT)
		self.schedules(self.employees[1:2], workflow_state=DSOT_REJECTED)
		[action] = self.run_script()
		self.assertEqual(self.not_filled(action), [(str(DAY), 2)])

	def test_a_schedule_with_no_workflow_state_fills_a_post(self):
		self.posts(1)
		self.schedules(self.employees[:1])
		self.assertEqual(self.run_script(), [])

	def test_ojt_schedule_does_not_count(self):
		self.posts(1)
		self.schedules(self.employees[:1], on_the_job_training=PREFIX + "OJT")
		[action] = self.run_script()
		self.assertEqual(self.not_filled(action), [(str(DAY), 1)])

	def test_not_returned_from_leave_employee_does_not_count(self):
		self.posts(1)
		self.schedules(self.employees[:1])
		frappe.db.set_value("Employee", self.employees[0], "status", "Not Returned from Leave", update_modified=False)
		[action] = self.run_script()
		self.assertEqual(self.not_filled(action), [(str(DAY), 1)])

	def test_submitted_on_leave_attendance_does_not_count(self):
		self.posts(2)
		self.schedules(self.employees[:2])
		for employee, docstatus in ((self.employees[0], 1), (self.employees[1], 0)):
			insert({
				"doctype": "Attendance", "name": self.next_name("ATT"), "employee": employee,
				"attendance_date": DAY, "status": "On Leave", "docstatus": docstatus,
			})
		[action] = self.run_script()
		# Only the submitted leave takes its employee out.
		self.assertEqual(self.not_filled(action), [(str(DAY), 1)])

	def test_more_posts_than_employees_is_not_filled(self):
		self.posts(3)
		self.schedules(self.employees[:1])
		[action] = self.run_script()
		self.assertEqual(self.not_filled(action), [(str(DAY), 2)])
		self.assertEqual(self.over_filled(action), [])
		self.assertEqual(
			(str(action.start_date), str(action.end_date), action.operations_role, action.operations_shift),
			("2099-01-15", "2099-01-31", ROLE, SHIFT),
		)
		self.assertEqual((action.operations_site, action.project), (SITE, PROJECT))
		self.assertEqual((action.supervisor, action.site_supervisor), (self.supervisor, self.supervisor))
		self.assertEqual(action.repeat_count, 1)
		self.assertEqual(self.result["actions_created"], 1)

	def test_more_employees_than_posts_is_over_filled(self):
		self.posts(1)
		self.schedules(self.employees)
		[action] = self.run_script()
		self.assertEqual(self.over_filled(action), [(str(DAY), 2)])
		self.assertEqual(self.not_filled(action), [])

	def test_next_month_gets_its_own_record(self):
		self.posts(1, day=date(2099, 2, 10))
		[action] = self.run_script()
		self.assertEqual((str(action.start_date), str(action.end_date)), ("2099-02-01", "2099-02-28"))
		self.assertEqual(self.not_filled(action), [("2099-02-10", 1)])

	def test_role_with_no_contract_item_gets_nothing(self):
		self.posts(2, role=ROLE_NO_CONTRACT)
		self.schedules(self.employees, role=ROLE_NO_CONTRACT)
		self.assertEqual(self.run_script(), [])

	def test_inactive_shift_gets_nothing(self):
		self.schedules(self.employees[:1], shift=SHIFT_INACTIVE)
		self.assertEqual(self.run_script(), [])

	def test_repeat_count_is_yesterdays_plus_one(self):
		for start_date, repeat_count in ((TODAY, 4), (date(2099, 2, 1), 2)):
			insert({
				"doctype": "Roster Post Actions", "name": self.next_name("RPA"), "start_date": start_date,
				"end_date": date(2099, 2, 28), "operations_role": ROLE, "operations_shift": SHIFT,
				"project": PREFIX + "OLD", "supervisor": self.supervisor, "repeat_count": repeat_count,
				"creation": "2099-01-13 06:15:00", "modified": "2099-01-13 06:15:00",
			})
		self.posts(1)
		self.posts(1, day=date(2099, 2, 10))
		actions = self.run_script()
		self.assertEqual([action.repeat_count for action in actions], [5, 3])

	def test_shift_with_no_supervisor_is_logged_and_the_run_carries_on(self):
		self.posts(1, shift=SHIFT_NO_SUPERVISOR)
		self.posts(1)
		[action] = self.run_script(errors=1)
		self.assertEqual(action.operations_shift, SHIFT)
		self.assertEqual(self.log_error.call_args.kwargs["title"], "Error while creating roster post actions")
		self.assertEqual(self.result["actions_created"], 1)


class TestCronMovedToProcessa(FrappeTestCase):
	def test_scheduler_entry_removed(self):
		from one_fm import hooks

		jobs = [m for methods in hooks.scheduler_events.get("cron", {}).values() for m in methods]
		self.assertNotIn("one_fm.one_fm.doctype.roster_post_actions.roster_post_actions.create", jobs)
