# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script the Initiate Default Shift Checker Scheduler process runs on its daily timer.

The script lives on the site and moves between sites with the process export, so its body is
mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted from the
reviewed one. The body replaces the removed default_shift_checker.create_default_shift_checker.
"""

from unittest.mock import patch

import frappe
from frappe.query_builder import DocType
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, now_datetime

SCRIPTS = {
	"Create Default Shift Checkers": """# Daily at 04:10: one Pending Default Shift Checker per active shift-working employee whose Basic working
# days break the shift rule more often than the threshold allows, for two periods: tomorrow to the end of
# this month, and the whole of next month. Three checks per period:
# - regular employees: days outside their default shift, above "Default Shift Checker Threshold";
# - Day Off Relievers: days on their own shift, above "Day Off Reliever Default Shift Checker Threshold";
# - Weekend Relievers: days on their own shift, above 27 in a 31-day month, else 26.
# Day Off OT and annual-leave cover are not counted. A count equal to the threshold is compliant.
# Employees of a Project with "Exclude from Default Shift Checker" (or no Project) are skipped.
# repeat_count carries on from yesterday's checker for the same period.
# An employee that fails is logged and the run carries on.
# The timer sweep stops after 5 minutes, so the map pass only queues this script on the long queue.
# The queued pass has in_background set and does the work.
if not task_data.get("in_background"):
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=3600,
		job_id="Create Default Shift Checkers",
		deduplicate=True,
		script_name="Create Default Shift Checkers",
	)
	result["queued"] = True
else:
	getdate = frappe.utils.getdate
	add_days = frappe.utils.add_days
	nowdate = frappe.utils.nowdate
	get_first_day = frappe.utils.get_first_day
	get_last_day = frappe.utils.get_last_day

	Employee = frappe.qb.DocType("Employee")
	EmployeeSchedule = frappe.qb.DocType("Employee Schedule")
	Project = frappe.qb.DocType("Project")

	# Authorised Day Off OT and annual-leave cover are not evidence of a mis-allocated shift.
	# The same criterion feeds the count and the listed dates, so the two always agree.
	counted = (EmployeeSchedule.day_off_ot == 0) & (EmployeeSchedule.is_annual_leave_reliever == 0)

	threshold_fields = {
		"regular": "default_shift_checker_threshold",
		"day_off_reliever": "day_off_reliever_default_shift_checker_threshold",
		"weekend_reliever": "weekend_reliever_default_shift_checker_threshold",
	}
	comments = {
		"regular": "Shift Mismatch: Employee is scheduled {0} day(s) outside their defined default shift allocation. Either relocate the shift to match the employee's default shift allocation or update the employee's default shift allocation.",
		"day_off_reliever": "The Day OFF Reliever is scheduled for {0} day(s) in the same shift. Either re-assign the excess days to a different shift or if the current assignment is long-term, remove the employee from the Day OFF Reliever role.",
		"weekend_reliever": "The Weekend Reliever is scheduled for {0} day(s) in the same shift. Either re-assign the excess days to a different shift or if the current assignment is long-term, remove the employee from the Weekend Reliever role.",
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
		for category in ("regular", "day_off_reliever", "weekend_reliever"):
			is_reliever = category != "regular"
			if category == "weekend_reliever":
				# Days in the month decide it; the static setting is not used.
				threshold = 27 if get_last_day(start_date).day == 31 else 26
			else:
				threshold = frappe.db.get_single_value("ONEFM General Setting", threshold_fields[category]) or 0

			conditions = (
				(Employee.status == "Active")
				& (Employee.shift_working == 1)
				& (Employee.shift.isnotnull())
				& (EmployeeSchedule.employee_availability == "Working")
				& (EmployeeSchedule.roster_type == "Basic")
				& counted
				& (EmployeeSchedule.date.between(start_date, end_date))
				& (Project.custom_exclude_from_default_shift_checker != 1)
			)
			if is_reliever:
				conditions &= EmployeeSchedule.shift == Employee.shift
			else:
				conditions &= EmployeeSchedule.shift != Employee.shift
			if category == "day_off_reliever":
				conditions &= Employee.custom_is_reliever == 1
			elif category == "weekend_reliever":
				conditions &= Employee.custom_is_weekend_reliever == 1
			else:
				conditions &= (Employee.custom_is_reliever == 0) & (Employee.custom_is_weekend_reliever == 0)

			employees = (
				frappe.qb.from_(Employee)
				.join(EmployeeSchedule).on(Employee.name == EmployeeSchedule.employee)
				.left_join(Project).on(Employee.project == Project.name)
				.select(
					Employee.name.as_("employee"),
					Employee.shift.as_("default_shift"),
					Employee.site.as_("default_site"),
				)
				.where(conditions)
				.groupby(Employee.name)
				.having(frappe.qb.functions("COUNT", EmployeeSchedule.shift) > threshold)
			).run(as_dict=True)

			for employee in employees:
				try:
					# This month's checker started yesterday; next month's always starts on the 1st.
					if start_date.month == today.month and start_date.year == today.year:
						previous_start = add_days(start_date, -1)
					else:
						previous_start = get_first_day(start_date)
					yesterday_repeat_count = frappe.db.get_value(
						"Default Shift Checker",
						{
							"employee": employee.employee,
							"start_date": previous_start,
							"creation": ["between", [add_days(nowdate(), -1), nowdate()]],
						},
						"repeat_count",
					)

					shift_condition = (
						(EmployeeSchedule.shift == employee.default_shift)
						if is_reliever
						else (EmployeeSchedule.shift != employee.default_shift)
					)
					rows = (
						frappe.qb.from_(EmployeeSchedule)
						.select(EmployeeSchedule.shift, EmployeeSchedule.date)
						.where(
							(EmployeeSchedule.employee == employee.employee)
							& shift_condition
							& (EmployeeSchedule.employee_availability == "Working")
							& (EmployeeSchedule.roster_type == "Basic")
							& counted
							& EmployeeSchedule.date.between(start_date, end_date)
						)
					).run(as_dict=True)
					shifts = {}
					for row in rows:
						entry = shifts.setdefault(row.shift, {"dates": [], "count": 0})
						entry["dates"].append(row.date.strftime("%Y-%m-%d") if hasattr(row.date, "strftime") else str(row.date))
						entry["count"] += 1

					checker = frappe.new_doc("Default Shift Checker")
					checker.employee = employee.employee
					checker.start_date = start_date
					checker.end_date = end_date
					checker.repeat_count = (yesterday_repeat_count or 0) + 1
					checker.site_supervisor = frappe.db.get_value("Operations Site", employee.default_site, "site_supervisor")
					table = "reliever_assigned_to_the_same_shift" if is_reliever else "assigned_shifts_outside_default_shift"
					count = 0
					for shift_name, data in shifts.items():
						count += data["count"]
						checker.append(table, {
							"operations_shift": shift_name,
							"schedule_dates": ", ".join(data["dates"]),
							"count": data["count"],
						})
					if category == "day_off_reliever":
						checker.is_day_off_reliever = 1
					elif category == "weekend_reliever":
						checker.is_weekend_reliever = 1
					checker.comment = comments[category].format(count)
					checker.insert()
					created += 1
				except Exception as error:
					frappe.log_error(title="Default Shift Checker Error", message=str(error))
					failed += 1

	result["created"] = created
	result["failed"] = failed
""",
}

SCRIPT = "Create Default Shift Checkers"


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


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestScriptQueuesItself(FrappeTestCase):
	def test_map_pass_only_queues_the_script_on_the_long_queue(self):
		with patch("frappe.enqueue") as enqueue, patch("frappe.new_doc") as new_doc:
			result = run()
		enqueue.assert_called_once_with(
			"one_fm.grd.processa.run_server_script_in_background",
			queue="long",
			timeout=3600,
			job_id=SCRIPT,
			deduplicate=True,
			script_name=SCRIPT,
		)
		new_doc.assert_not_called()
		self.assertEqual(result, {"queued": True})


class TestCreateDefaultShiftCheckers(FrappeTestCase):
	"""Runs the queued pass against Employee Schedule rows written for one employee in 2099,
	where no real roster rows exist."""

	def setUp(self):
		# Rows are written per test; roll them back after each one, not only at class end.
		self.addCleanup(frappe.db.rollback)
		Employee = DocType("Employee")
		Project = DocType("Project")
		rows = (
			frappe.qb.from_(Employee)
			.join(Project).on(Employee.project == Project.name)
			.select(Employee.name, Employee.shift, Employee.project)
			.where(
				(Employee.status == "Active")
				& (Employee.shift_working == 1)
				& Employee.shift.isnotnull()
				& (Employee.shift != "")
				& (Project.custom_exclude_from_default_shift_checker == 0)
			)
			.limit(1)
		).run(as_dict=True)
		if not rows:
			self.skipTest("no active shift-working employee on a checked project")
		self.employee, self.default_shift, self.project = rows[0].name, rows[0].shift, rows[0].project

		other = frappe.get_all(
			"Operations Shift", filters={"name": ["!=", self.default_shift]}, pluck="name", limit=1
		)
		if not other:
			self.skipTest("needs a second Operations Shift")
		self.other_shift = other[0]

		frappe.db.set_single_value("ONEFM General Setting", "default_shift_checker_threshold", 3)
		frappe.db.set_single_value("ONEFM General Setting", "day_off_reliever_default_shift_checker_threshold", 3)
		self.set_reliever(day_off=0, weekend=0)
		self.use_month("2099-01-01")

	def use_month(self, month_start):
		"""The first period of the run is month_start to its month end (today is the day before)."""
		self.month_start = getdate(month_start)
		self.next_day = 0

	def set_reliever(self, day_off, weekend):
		frappe.db.set_value(
			"Employee",
			self.employee,
			{"custom_is_reliever": day_off, "custom_is_weekend_reliever": weekend},
			update_modified=False,
		)

	def schedule(self, shift, days, day_off_ot=0, annual_leave=0):
		for _ in range(days):
			date = add_days(self.month_start, self.next_day)
			self.next_day += 1
			frappe.get_doc(
				{
					"doctype": "Employee Schedule",
					"name": f"{date}_{self.employee}_Basic",
					"employee": self.employee,
					"date": date,
					"shift": shift,
					"employee_availability": "Working",
					"roster_type": "Basic",
					"day_off_ot": day_off_ot,
					"is_annual_leave_reliever": annual_leave,
				}
			).db_insert()

	def run_script(self):
		today = add_days(self.month_start, -1)
		real_getdate = frappe.utils.getdate

		def fixed_getdate(*args, **kwargs):
			return today if not args and not kwargs else real_getdate(*args, **kwargs)

		# The checker's notification email fails on sites without an outgoing account.
		with patch("frappe.utils.getdate", side_effect=fixed_getdate), patch("frappe.db.commit"), patch(
			"frappe.log_error"
		) as log_error, patch("one_fm.overrides.notification_log.custom_send_notification_email"):
			result = run(in_background=True)
		self.assertFalse(log_error.called, msg=log_error.call_args)
		self.assertEqual(result["failed"], 0)
		return [
			frappe.get_doc("Default Shift Checker", name)
			for name in frappe.get_all(
				"Default Shift Checker",
				filters={"employee": self.employee, "start_date": self.month_start},
				pluck="name",
				order_by="creation",
			)
		]

	def test_annual_leave_cover_is_neither_counted_nor_listed(self):
		self.schedule(self.other_shift, 5, annual_leave=1)
		self.assertEqual(self.run_script(), [])

	def test_day_off_ot_is_neither_counted_nor_listed(self):
		self.schedule(self.other_shift, 5, day_off_ot=1)
		self.assertEqual(self.run_script(), [])

	def test_a_mix_is_flagged_only_when_genuine_days_exceed_the_threshold(self):
		self.schedule(self.other_shift, 3)
		self.schedule(self.other_shift, 2, annual_leave=1)
		self.schedule(self.other_shift, 2, day_off_ot=1)
		self.assertEqual(self.run_script(), [], msg="3 genuine days sit on the threshold of 3")

		self.schedule(self.other_shift, 1)
		checker = self.run_script()[0]
		listed = [
			d.strip()
			for row in checker.assigned_shifts_outside_default_shift
			for d in row.schedule_dates.split(",")
		]
		self.assertEqual(sum(row.count for row in checker.assigned_shifts_outside_default_shift), 4)
		self.assertEqual(len(listed), 4)
		self.assertNotIn(str(add_days(self.month_start, 3)), listed, "annual-leave cover is listed")
		self.assertNotIn(str(add_days(self.month_start, 5)), listed, "Day Off OT is listed")
		self.assertTrue(checker.comment.startswith("Shift Mismatch: Employee is scheduled 4 day(s)"), checker.comment)
		self.assertEqual((checker.end_date, checker.repeat_count), (getdate("2099-01-31"), 1))

	def test_an_excluded_project_is_skipped(self):
		frappe.db.set_value("Project", self.project, "custom_exclude_from_default_shift_checker", 1, update_modified=False)
		self.schedule(self.other_shift, 5)
		self.assertEqual(self.run_script(), [])

	def test_repeat_count_carries_on_from_yesterday(self):
		self.schedule(self.other_shift, 4)
		first = self.run_script()[0]
		frappe.db.set_value("Default Shift Checker", first.name, {"repeat_count": 4,
			"creation": add_days(now_datetime(), -1)}, update_modified=False)
		self.assertEqual([c.repeat_count for c in self.run_script()], [4, 5])

	def test_day_off_reliever_on_its_own_shift(self):
		self.set_reliever(day_off=1, weekend=0)
		self.schedule(self.default_shift, 3)
		self.assertEqual(self.run_script(), [])

		self.schedule(self.default_shift, 1)
		checker = self.run_script()[0]
		self.assertEqual(checker.is_day_off_reliever, 1)
		self.assertEqual([(r.operations_shift, r.count) for r in checker.reliever_assigned_to_the_same_shift],
			[(self.default_shift, 4)])
		self.assertTrue(checker.comment.startswith("The Day OFF Reliever is scheduled for 4 day(s)"), checker.comment)

	def assert_weekend_threshold(self, month_start, threshold):
		self.use_month(month_start)
		self.set_reliever(day_off=0, weekend=1)
		self.schedule(self.default_shift, threshold)
		self.assertEqual(self.run_script(), [], f"{threshold} days in {month_start} are compliant")

		self.schedule(self.default_shift, 1)
		checker = self.run_script()[0]
		self.assertEqual(checker.is_weekend_reliever, 1)
		self.assertTrue(
			checker.comment.startswith(f"The Weekend Reliever is scheduled for {threshold + 1} day(s)"),
			checker.comment,
		)

	def test_weekend_reliever_threshold_is_27_in_a_31_day_month(self):
		self.assert_weekend_threshold("2099-03-01", 27)

	def test_weekend_reliever_threshold_is_26_in_a_30_day_month(self):
		self.assert_weekend_threshold("2099-04-01", 26)

	def test_weekend_reliever_threshold_is_26_in_february(self):
		self.assert_weekend_threshold("2099-02-01", 26)

	def test_weekend_reliever_excused_days_are_not_counted(self):
		self.set_reliever(day_off=0, weekend=1)
		# 27 genuine days is exactly the 31-day-month limit; 4 excused days fill the month.
		self.schedule(self.default_shift, 27)
		self.schedule(self.default_shift, 2, annual_leave=1)
		self.schedule(self.default_shift, 2, day_off_ot=1)
		self.assertEqual(self.run_script(), [])


class TestCronMovedToProcessa(FrappeTestCase):
	def test_scheduler_entry_removed(self):
		from one_fm import hooks

		jobs = [m for methods in hooks.scheduler_events.get("cron", {}).values() for m in methods]
		self.assertNotIn(
			"one_fm.operations.doctype.default_shift_checker.default_shift_checker.create_default_shift_checker", jobs
		)
