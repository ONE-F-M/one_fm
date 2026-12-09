# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script the Roster Automation Scheduler process runs as its script task.

The script lives on the site and moves between sites with the process export, so its
body is mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase


SCRIPT_NAME = "Roster Automation Create Employee Schedules"

SCRIPTS = {
	SCRIPT_NAME: r"""# On the 1st of every month at 00:00: Basic Employee Schedules for the whole of next month for every
# Active employee whose shift has Automate Roster ticked.
# Rules:
# - Approved Annual Leave and Leave Without Pay days get no schedule.
# - Days before joining and after relieving get no schedule.
# - Days off are prorated: round(days to schedule / days in the period * Number of Days Off).
# - Weekly: periods are Sunday to Saturday weeks; the days off are the last weekdays of the week
#   (2 days off = Friday and Saturday). Monthly: the days off are the last days of the employee's range.
# - A day off is saved as Working with Day Off OT ticked. Any other Day Off Category gets nothing.
# - A Basic schedule that already exists for the same employee, date and shift type is overwritten.
# An employee or day that fails is logged and the run carries on.
# The map runs this inside the timer sweep, which stops after 5 minutes, so that pass only queues
# this same script on the long queue. The queued pass has in_background set and does the work.
if not task_data.get("in_background"):
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=7200,
		job_id="Roster Automation Create Employee Schedules",
		deduplicate=True,
		script_name="Roster Automation Create Employee Schedules",
	)
	result["queued"] = True
else:
	getdate = frappe.utils.getdate
	add_days = frappe.utils.add_days
	date_diff = frappe.utils.date_diff
	get_first_day = frappe.utils.get_first_day
	get_last_day = frappe.utils.get_last_day
	cstr = frappe.utils.cstr

	today_date = getdate(frappe.utils.nowdate())
	target_month_start = get_first_day(frappe.utils.add_months(today_date, 1))
	target_month_end = get_last_day(frappe.utils.add_months(today_date, 1))

	# Sunday-to-Saturday weeks, clipped to the month.
	first_sunday = add_days(target_month_start, -((target_month_start.weekday() + 1) % 7))
	weeks = []
	for offset in range(0, date_diff(target_month_end, first_sunday) + 1, 7):
		week_start = add_days(first_sunday, offset)
		weeks.append((max(week_start, target_month_start), min(add_days(week_start, 6), target_month_end)))

	shift_names = [shift.name for shift in frappe.get_all("Operations Shift", filters={"automate_roster": 1}, fields=["name"])]
	employees = []
	if shift_names:
		employees = frappe.get_all(
			"Employee",
			filters={"shift": ["in", shift_names], "status": "Active"},
			fields=[
				"name", "employee_name", "department", "day_off_category", "number_of_days_off",
				"custom_operations_role_allocation", "shift", "date_of_joining", "relieving_date",
			],
		)

	leave_dates_by_employee = {}
	if employees:
		for row in frappe.get_all(
			"Leave Application",
			filters={
				"leave_type": ["in", ["Annual Leave", "Leave Without Pay"]],
				"status": "Approved",
				"from_date": ["<=", target_month_end],
				"to_date": [">=", target_month_start],
			},
			fields=["employee", "from_date", "to_date"],
		):
			from_date = getdate(row.from_date)
			leave_dates_by_employee.setdefault(row.employee, set()).update(
				add_days(from_date, i) for i in range(date_diff(getdate(row.to_date), from_date) + 1)
			)

	written = 0
	errors = 0
	for emp in employees:
		if not emp.shift or not emp.custom_operations_role_allocation:
			frappe.log_error(message=f"Missing shift or operations role for employee {emp.name}", title="Employee Schedule Creation Error")
			errors += 1
			continue
		try:
			shift_doc = frappe.get_doc("Operations Shift", emp.shift)
			role_doc = frappe.get_doc("Operations Role", emp.custom_operations_role_allocation)
		except frappe.DoesNotExistError:
			frappe.log_error(message=f"Invalid shift or operations role for employee {emp.name}", title="Employee Schedule Creation Error")
			errors += 1
			continue

		leave_dates = leave_dates_by_employee.get(emp.name, set())
		num_days_off = emp.number_of_days_off or 0
		if emp.day_off_category == "Weekly":
			ranges = weeks
		elif emp.day_off_category == "Monthly":
			ranges = [(target_month_start, target_month_end)]
		else:
			ranges = []

		for range_start, range_end in ranges:
			start_date = max(range_start, emp.date_of_joining) if emp.date_of_joining else range_start
			end_date = min(range_end, emp.relieving_date) if emp.relieving_date else range_end
			if emp.day_off_category == "Monthly":
				total_days_in_range = date_diff(get_last_day(end_date), get_first_day(start_date)) + 1
			else:
				total_days_in_range = 7
			active_days = date_diff(end_date, start_date) + 1
			leave_in_range = {d for d in leave_dates if start_date <= d <= end_date}
			actual_working_days = active_days - len(leave_in_range)
			if actual_working_days <= 0:
				continue
			days_off = round(actual_working_days / total_days_in_range * num_days_off)

			for day_offset in range(active_days):
				current_date = add_days(start_date, day_offset)
				if current_date in leave_in_range:
					continue
				if emp.day_off_category == "Weekly":
					is_day_off = (current_date.weekday() + 1) % 7 >= 7 - days_off
				else:
					is_day_off = day_offset >= active_days - days_off

				date_str = cstr(current_date)
				try:
					existing_schedule_name = frappe.get_value(
						"Employee Schedule",
						{"employee": emp.name, "date": date_str, "roster_type": "Basic", "shift_type": shift_doc.shift_type},
						"name",
					)
					creation_ts = frappe.utils.now()
					owner_user = frappe.session.user
					end_date_part = add_days(current_date, 1) if shift_doc.start_time > shift_doc.end_time else current_date
					schedule_values = {
						"employee_availability": "Working",
						"date": date_str,
						"shift": shift_doc.name,
						"site": shift_doc.site,
						"project": shift_doc.project,
						"shift_type": shift_doc.shift_type,
						"operations_role": role_doc.name,
						"post_abbrv": role_doc.post_abbrv,
						"roster_type": "Basic",
						"day_off_ot": 1 if is_day_off else 0,
						"start_datetime": frappe.utils.get_datetime(f"{date_str} {shift_doc.start_time}"),
						"end_datetime": frappe.utils.get_datetime(f"{cstr(end_date_part)} {shift_doc.end_time}"),
						"owner": owner_user,
						"modified_by": owner_user,
						"creation": creation_ts,
						"modified": creation_ts,
					}
					if existing_schedule_name:
						frappe.db.set_value("Employee Schedule", existing_schedule_name, schedule_values)
					else:
						schedule = frappe.new_doc("Employee Schedule")
						schedule.name = f"{date_str}_{emp.name}_Basic"
						schedule.employee = emp.name
						schedule.employee_name = emp.employee_name
						schedule.department = emp.department
						schedule.update(schedule_values)
						schedule.insert()
					written += 1
				except Exception as e:
					frappe.log_error(
						message=f"Error for employee {emp.name} on {date_str}: {str(e)} \nTraceback: {frappe.get_traceback()}",
						title="Employee Schedule Error",
					)
					errors += 1
		frappe.db.commit()

	result["target_month_start"] = str(target_month_start)
	result["employees"] = len(employees)
	result["schedules_written"] = written
	result["errors"] = errors
""",
}


def run(script_name, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": None,
		"task_data": task_data,
		"result": result,
		"context_doctype": None,
		"context_docname": None,
		"bpmn_id": "test",
	}
	with patch("frappe.msgprint"):
		exec(SCRIPTS[script_name], namespace)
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
		with patch("frappe.enqueue") as enqueue, patch("frappe.get_all") as get_all:
			result = run(SCRIPT_NAME)
		enqueue.assert_called_once_with(
			"one_fm.grd.processa.run_server_script_in_background",
			queue="long",
			timeout=7200,
			job_id=SCRIPT_NAME,
			deduplicate=True,
			script_name=SCRIPT_NAME,
		)
		get_all.assert_not_called()
		self.assertEqual(result, {"queued": True})


class FakeSchedule(frappe._dict):
	def insert(self):
		self.test.check_insert(self)
		self.test.inserted.append(self)


class TestCreateEmployeeSchedules(FrappeTestCase):
	"""Runs on 2027-01-15, so the target month is February 2027 (28 days, 1 Feb is a Monday)."""

	def setUp(self):
		self.employees = []
		self.leaves = []
		self.existing = {}
		self.fail_on = set()
		self.inserted = []
		self.updated = []
		self.shift = frappe._dict(
			name="TEST-SHIFT", shift_type="Day", site="TEST-SITE", project="TEST-PROJECT",
			start_time="08:00:00", end_time="16:00:00",
		)

	def employee(self, name, day_off_category="Monthly", number_of_days_off=2, role="TEST-ROLE", **kwargs):
		self.employees.append(frappe._dict(
			name=name, employee_name=name, department="TEST-DEPT", day_off_category=day_off_category,
			number_of_days_off=number_of_days_off, custom_operations_role_allocation=role, shift="TEST-SHIFT",
			date_of_joining=kwargs.get("date_of_joining"), relieving_date=kwargs.get("relieving_date"),
		))

	def get_all(self, doctype, filters=None, fields=None, **kwargs):
		if doctype == "Operations Shift":
			self.assertEqual(filters, {"automate_roster": 1})
			return [frappe._dict(name="TEST-SHIFT")]
		if doctype == "Employee":
			self.assertEqual(filters, {"shift": ["in", ["TEST-SHIFT"]], "status": "Active"})
			return self.employees
		if doctype == "Leave Application":
			self.assertEqual(filters["leave_type"], ["in", ["Annual Leave", "Leave Without Pay"]])
			self.assertEqual(filters["status"], "Approved")
			return [frappe._dict(employee=e, from_date=f, to_date=t) for e, f, t in self.leaves]
		raise AssertionError(doctype)

	def get_doc(self, doctype, name=None):
		if doctype == "Operations Shift":
			return self.shift
		if doctype == "Operations Role" and name == "TEST-ROLE":
			return frappe._dict(name="TEST-ROLE", post_abbrv="TR")
		raise frappe.DoesNotExistError(doctype, name)

	def get_value(self, doctype, filters, fieldname):
		self.assertEqual(filters["roster_type"], "Basic")
		self.assertEqual(filters["shift_type"], "Day")
		return self.existing.get((filters["employee"], filters["date"]))

	def new_doc(self, doctype):
		self.assertEqual(doctype, "Employee Schedule")
		return FakeSchedule(test=self)

	def check_insert(self, schedule):
		if schedule.date in self.fail_on:
			raise frappe.ValidationError("boom")

	def run_script(self):
		with patch("frappe.utils.nowdate", return_value="2027-01-15"), \
			patch("frappe.get_all", side_effect=self.get_all), \
			patch("frappe.get_doc", side_effect=self.get_doc), \
			patch("frappe.get_value", side_effect=self.get_value), \
			patch("frappe.new_doc", side_effect=self.new_doc), \
			patch("frappe.db.set_value", side_effect=lambda dt, name, values: self.updated.append((name, values))), \
			patch("frappe.db.commit"), \
			patch("frappe.log_error") as log:
			result = run(SCRIPT_NAME, in_background=True)
		self.log = log
		return result

	def rows(self, employee):
		return {r.date: r for r in self.inserted if r.employee == employee}

	def days_off(self, employee):
		return sorted(d for d, r in self.rows(employee).items() if r.day_off_ot)

	def test_monthly_days_off_are_the_last_days_of_next_month(self):
		self.employee("EMP-M")
		result = self.run_script()
		rows = self.rows("EMP-M")
		self.assertEqual(len(rows), 28)
		self.assertEqual(min(rows), "2027-02-01")
		self.assertEqual(max(rows), "2027-02-28")
		self.assertEqual(self.days_off("EMP-M"), ["2027-02-27", "2027-02-28"])
		self.assertTrue(all(r.employee_availability == "Working" for r in rows.values()))
		self.assertTrue(all(r.roster_type == "Basic" for r in rows.values()))
		first = rows["2027-02-01"]
		self.assertEqual(first.name, "2027-02-01_EMP-M_Basic")
		self.assertEqual((first.shift, first.site, first.project, first.operations_role, first.post_abbrv),
			("TEST-SHIFT", "TEST-SITE", "TEST-PROJECT", "TEST-ROLE", "TR"))
		self.assertEqual(str(first.start_datetime), "2027-02-01 08:00:00")
		self.assertEqual(str(first.end_datetime), "2027-02-01 16:00:00")
		self.assertEqual(result, {"target_month_start": "2027-02-01", "employees": 1, "schedules_written": 28, "errors": 0})

	def test_weekly_days_off_are_friday_and_saturday(self):
		self.employee("EMP-W", day_off_category="Weekly")
		self.run_script()
		self.assertEqual(len(self.rows("EMP-W")), 28)
		# 28 Feb is alone in its week: round(1 / 7 * 2) = 0 days off.
		self.assertEqual(self.days_off("EMP-W"), [
			"2027-02-05", "2027-02-06", "2027-02-12", "2027-02-13",
			"2027-02-19", "2027-02-20", "2027-02-26", "2027-02-27",
		])

	def test_weekly_partial_week_is_prorated(self):
		self.employee("EMP-W", day_off_category="Weekly", number_of_days_off=1)
		self.run_script()
		# 1-6 Feb: round(6 / 7 * 1) = 1, the Saturday; full weeks: 1, the Saturday; 28 Feb: 0.
		self.assertEqual(self.days_off("EMP-W"), ["2027-02-06", "2027-02-13", "2027-02-20", "2027-02-27"])

	def test_approved_leave_days_get_no_schedule(self):
		self.employee("EMP-M")
		self.leaves = [("EMP-M", date(2027, 1, 30), date(2027, 2, 2)), ("EMP-M", date(2027, 2, 10), date(2027, 2, 10))]
		self.run_script()
		rows = self.rows("EMP-M")
		self.assertEqual(len(rows), 25)
		for leave_day in ("2027-02-01", "2027-02-02", "2027-02-10"):
			self.assertNotIn(leave_day, rows)
		# round(25 / 28 * 2) = 2
		self.assertEqual(self.days_off("EMP-M"), ["2027-02-27", "2027-02-28"])

	def test_leave_of_another_employee_is_ignored(self):
		self.employee("EMP-M")
		self.leaves = [("EMP-OTHER", date(2027, 2, 1), date(2027, 2, 28))]
		self.run_script()
		self.assertEqual(len(self.rows("EMP-M")), 28)

	def test_whole_month_on_leave_gets_nothing(self):
		self.employee("EMP-M")
		self.leaves = [("EMP-M", date(2027, 1, 20), date(2027, 3, 5))]
		result = self.run_script()
		self.assertEqual(self.rows("EMP-M"), {})
		self.assertEqual(result["schedules_written"], 0)

	def test_mid_month_joiner_is_clipped_and_prorated(self):
		self.employee("EMP-J", number_of_days_off=4, date_of_joining=date(2027, 2, 15))
		self.run_script()
		rows = self.rows("EMP-J")
		self.assertEqual(min(rows), "2027-02-15")
		self.assertEqual(len(rows), 14)
		# round(14 / 28 * 4) = 2
		self.assertEqual(self.days_off("EMP-J"), ["2027-02-27", "2027-02-28"])

	def test_relieving_date_clips_the_range(self):
		self.employee("EMP-R", relieving_date=date(2027, 2, 10))
		self.run_script()
		rows = self.rows("EMP-R")
		self.assertEqual(sorted(rows)[-1], "2027-02-10")
		self.assertEqual(len(rows), 10)
		# round(10 / 28 * 2) = 1, the last day of the clipped range.
		self.assertEqual(self.days_off("EMP-R"), ["2027-02-10"])

	def test_joined_before_the_month_is_not_clipped(self):
		self.employee("EMP-OLD", date_of_joining=date(2020, 1, 1))
		self.run_script()
		self.assertEqual(len(self.rows("EMP-OLD")), 28)

	def test_existing_basic_row_is_updated_not_duplicated(self):
		self.employee("EMP-M")
		self.existing[("EMP-M", "2027-02-28")] = "EXISTING-ES"
		result = self.run_script()
		self.assertNotIn("2027-02-28", self.rows("EMP-M"))
		self.assertEqual(len(self.rows("EMP-M")), 27)
		self.assertEqual(len(self.updated), 1)
		name, values = self.updated[0]
		self.assertEqual(name, "EXISTING-ES")
		self.assertEqual((values["date"], values["day_off_ot"], values["employee_availability"]), ("2027-02-28", 1, "Working"))
		self.assertEqual(result["schedules_written"], 28)

	def test_overnight_shift_ends_the_next_day(self):
		self.shift.update(start_time="20:00:00", end_time="04:00:00")
		self.employee("EMP-M")
		self.run_script()
		row = self.rows("EMP-M")["2027-02-28"]
		self.assertEqual(str(row.start_datetime), "2027-02-28 20:00:00")
		self.assertEqual(str(row.end_datetime), "2027-03-01 04:00:00")

	def test_missing_or_invalid_operations_role_is_logged_and_skipped(self):
		self.employee("EMP-NOROLE", role=None)
		self.employee("EMP-BADROLE", role="DOES-NOT-EXIST")
		self.employee("EMP-M")
		result = self.run_script()
		self.assertEqual(self.rows("EMP-NOROLE"), {})
		self.assertEqual(self.rows("EMP-BADROLE"), {})
		self.assertEqual(len(self.rows("EMP-M")), 28)
		titles = [c.kwargs.get("title") for c in self.log.call_args_list]
		self.assertEqual(titles, ["Employee Schedule Creation Error", "Employee Schedule Creation Error"])
		self.assertEqual(result["errors"], 2)

	def test_failed_day_is_logged_and_the_run_carries_on(self):
		self.employee("EMP-M")
		self.fail_on = {"2027-02-03"}
		result = self.run_script()
		self.assertEqual(len(self.rows("EMP-M")), 27)
		titles = [c.kwargs.get("title") for c in self.log.call_args_list]
		self.assertEqual(titles, ["Employee Schedule Error"])
		self.assertEqual((result["schedules_written"], result["errors"]), (27, 1))

	def test_other_day_off_category_gets_nothing(self):
		self.employee("EMP-X", day_off_category=None)
		result = self.run_script()
		self.assertEqual(self.inserted, [])
		self.assertEqual((result["employees"], result["errors"]), (1, 0))


class TestCronMovedToProcessa(FrappeTestCase):
	def test_scheduler_entry_removed(self):
		from one_fm import hooks

		jobs = [m for methods in hooks.scheduler_events.get("cron", {}).values() for m in methods]
		self.assertNotIn("one_fm.one_fm.page.roster.roster.create_employee_schedule", jobs)
