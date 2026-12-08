# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-005258: the Roster never writes a schedule over approved leave.

schedule_staff filtered the leave days out, but extreme_schedule rebuilt the whole date
range whenever an end date was set and put them back, so a man on approved Annual Leave
was rostered as Working (HD Ticket 1958282). The filter now sits in extreme_schedule,
which every roster path goes through.

The tests run in a 2030 window nobody is rostered in, on real Operations data from the
site. Leave and attendance are written straight to the table so no leave controller side
effect runs, and extreme_schedule's own commit is patched out so the transaction is rolled
back when the test ends.
"""

import unittest
from unittest.mock import patch

import frappe
from frappe.query_builder import DocType
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, now

from one_fm.one_fm.page.roster.roster import (
	drop_leave_dates,
	extreme_schedule,
	format_date_runs,
	get_employee_leave_attendance,
	leave_skipped_message,
	schedule_staff,
)

WINDOW_START = "2030-03-02"
WINDOW_END = "2030-03-08"

# Long contracts are rostered years ahead on a copy of production, so the fixtures only
# take a role and employees with nothing at all in these two months (the checker's window
# when "today" is 1 March 2030).
QUIET_START = "2030-03-01"
QUIET_END = "2030-04-30"


def busy_in_quiet_window(doctype, field):
	return set(frappe.get_all(
		doctype,
		filters={"date": ["between", [QUIET_START, QUIET_END]]},
		pluck=field,
		distinct=True,
	))


def find_operations_role(require_contract=False):
	"""An active Operations Role whose shift, site and project are active, with its posts.

	With require_contract, the role must also be sold as a Post Schedule contract item,
	because the daily checker ignores every other role.
	"""
	Role = DocType("Operations Role")
	Shift = DocType("Operations Shift")
	Site = DocType("Operations Site")
	Project = DocType("Project")
	Post = DocType("Operations Post")

	candidates = (
		frappe.qb.from_(Role)
		.join(Shift).on(Shift.name == Role.shift)
		.join(Site).on(Site.name == Shift.site)
		.join(Project).on(Project.name == Role.project)
		.select(
			Role.name.as_("operations_role"), Role.post_abbrv, Role.sale_item,
			Shift.name.as_("shift"), Shift.site, Shift.project,
		)
		.where(Role.status == "Active")
		.where(Shift.status == "Active")
		.where(Site.status == "Active")
		.where(Project.is_active == "Yes")
		.where(Role.post_abbrv.isnotnull())
		.where(Role.post_abbrv != "")
		.where(Shift.start_time.isnotnull())
		.where(Shift.end_time.isnotnull())
		.limit(300)
	).run(as_dict=True)

	busy_roles = busy_in_quiet_window("Employee Schedule", "operations_role") | busy_in_quiet_window(
		"Post Schedule", "operations_role"
	)

	for role in candidates:
		if role.operations_role in busy_roles:
			continue
		posts = (
			frappe.qb.from_(Post)
			.select(Post.name)
			.where(Post.post_template == role.operations_role)
			.where(Post.site_shift == role.shift)
			.where(Post.status == "Active")
		).run(pluck=True)
		if not 1 <= len(posts) <= 3:
			continue
		if require_contract and not is_post_schedule_item(role.project, role.sale_item):
			continue
		role.posts = posts
		return role

	return None


def is_post_schedule_item(project, item_code):
	Contracts = DocType("Contracts")
	Item = DocType("Contract Items Operation")
	return bool(
		(
			frappe.qb.from_(Contracts)
			.join(Item).on(Item.parent == Contracts.name)
			.select(Contracts.name)
			.where(Contracts.project == project)
			.where(Item.item_code == item_code)
			.where(Item.service_type == "Post Schedule")
			.limit(1)
		).run()
	)


def find_employees(count):
	"""Active employees who joined well before the test window, are not leaving, and have
	no schedule, attendance or leave in it."""
	busy = busy_in_quiet_window("Employee Schedule", "employee")
	busy |= set(frappe.get_all(
		"Attendance",
		filters={"attendance_date": ["between", [QUIET_START, QUIET_END]]},
		pluck="employee",
		distinct=True,
	))
	busy |= set(frappe.get_all(
		"Leave Application",
		filters={"from_date": ["<=", QUIET_END], "to_date": [">=", QUIET_START]},
		pluck="employee",
		distinct=True,
	))
	employees = frappe.get_all(
		"Employee",
		filters={
			"status": "Active",
			"relieving_date": ["is", "not set"],
			"date_of_joining": ["<", "2029-01-01"],
		},
		fields=["name", "employee_name", "company"],
		order_by="name asc",
		limit=count + len(busy),
	)
	employees = [e for e in employees if e.name not in busy][:count]
	return employees if len(employees) == count else None


def insert_leave(employee, from_date, to_date, suffix):
	"""An approved, submitted Annual Leave Application, written straight to the table."""
	doc = frappe.get_doc({
		"doctype": "Leave Application",
		"name": f"TEST-WI5258-LAP-{suffix}",
		"employee": employee.name,
		"employee_name": employee.employee_name,
		"company": employee.company,
		"leave_type": "Annual Leave",
		"from_date": from_date,
		"to_date": to_date,
		"posting_date": from_date,
		"status": "Approved",
		"docstatus": 1,
		"creation": now(),
		"modified": now(),
	})
	doc.db_insert()
	return doc


def insert_on_leave_attendance(employee, attendance_date, suffix):
	frappe.get_doc({
		"doctype": "Attendance",
		"name": f"TEST-WI5258-ATT-{suffix}",
		"employee": employee.name,
		"employee_name": employee.employee_name,
		"company": employee.company,
		"attendance_date": attendance_date,
		"status": "On Leave",
		"docstatus": 1,
		"creation": now(),
		"modified": now(),
	}).db_insert()


def rostered_dates(employee):
	return sorted(
		getdate(day)
		for day in frappe.get_all(
			"Employee Schedule",
			filters={"employee": employee.name, "date": ["between", [WINDOW_START, WINDOW_END]]},
			pluck="date",
		)
	)


class TestRosterLeaveFilter(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.role = find_operations_role()
		cls.employees = find_employees(2)
		if not cls.role or not cls.employees:
			raise unittest.SkipTest("No active Operations Role or Employee on this site")

	def setUp(self):
		frappe.set_user("Administrator")
		self.patches = [
			patch.object(frappe.db, "commit"),
			patch.object(frappe, "enqueue"),
		]
		for p in self.patches:
			p.start()

	def tearDown(self):
		for p in self.patches:
			p.stop()
		frappe.db.rollback()

	def roster(self, employees, start_date=WINDOW_START, end_date=WINDOW_END):
		extreme_schedule(
			employees=[{"employee": e.name, "date": start_date} for e in employees],
			shift=self.role.shift,
			operations_role=self.role.operations_role,
			otRoster="false",
			start_date=start_date,
			end_date=end_date,
			keep_days_off=0,
			day_off_ot=0,
			employee_list=[e.name for e in employees],
		)

	def test_leave_overlapping_the_start_is_found(self):
		"""A leave already running on the first day counts for the days still left."""
		employee = self.employees[0]
		insert_leave(employee, "2030-02-25", "2030-03-04", "overlap")

		days = get_employee_leave_attendance([employee.name], WINDOW_START, WINDOW_END)

		self.assertEqual(
			sorted(getdate(d) for d in days[employee.name] if getdate(d) >= getdate(WINDOW_START)),
			[getdate("2030-03-02"), getdate("2030-03-03"), getdate("2030-03-04")],
		)

	def test_leave_outside_the_range_is_ignored(self):
		employee = self.employees[0]
		insert_leave(employee, "2030-03-20", "2030-03-25", "outside")

		days = get_employee_leave_attendance([employee.name], WINDOW_START, WINDOW_END)

		self.assertNotIn(employee.name, days)

	def test_range_roster_skips_approved_leave(self):
		"""The reported path: a range with an end date over approved Annual Leave."""
		on_leave, other = self.employees
		insert_leave(on_leave, "2030-03-04", "2030-03-06", "range")

		self.roster([on_leave, other])

		self.assertEqual(
			rostered_dates(on_leave),
			[getdate(d) for d in ("2030-03-02", "2030-03-03", "2030-03-07", "2030-03-08")],
		)
		self.assertEqual(len(rostered_dates(other)), 7)

	def test_range_roster_skips_on_leave_attendance(self):
		"""On Leave attendance of any leave type is enough to skip the date."""
		employee = self.employees[0]
		insert_on_leave_attendance(employee, "2030-03-05", "att")

		self.roster([employee])

		self.assertNotIn(getdate("2030-03-05"), rostered_dates(employee))
		self.assertEqual(len(rostered_dates(employee)), 6)

	def test_selected_days_roster_skips_approved_leave(self):
		"""No end date: only the selected days are rostered, and leave still wins."""
		employee = self.employees[0]
		insert_leave(employee, "2030-03-05", "2030-03-05", "selected")

		extreme_schedule(
			employees=[
				{"employee": employee.name, "date": "2030-03-04"},
				{"employee": employee.name, "date": "2030-03-05"},
			],
			shift=self.role.shift,
			operations_role=self.role.operations_role,
			otRoster="false",
			start_date="2030-03-04",
			end_date=None,
			keep_days_off=0,
			day_off_ot=0,
			employee_list=[employee.name],
		)

		self.assertEqual(rostered_dates(employee), [getdate("2030-03-04")])

	def test_every_date_on_leave_throws_and_writes_nothing(self):
		employee = self.employees[0]
		insert_leave(employee, "2030-03-01", "2030-03-10", "all")

		with self.assertRaises(frappe.ValidationError):
			self.roster([employee])

		self.assertEqual(rostered_dates(employee), [])

	def test_schedule_staff_with_end_date_skips_leave(self):
		"""End to end through the whitelisted method the Roster board calls."""
		employee = self.employees[0]
		insert_leave(employee, "2030-03-06", "2030-03-08", "staff")

		frappe.local.response = frappe._dict()
		schedule_staff(
			employees=frappe.as_json([{"employee": employee.name, "date": WINDOW_START}]),
			shift=self.role.shift,
			operations_role=self.role.operations_role,
			otRoster="false",
			start_date=WINDOW_START,
			project_end_date=0,
			end_date=WINDOW_END,
		)

		# schedule_staff answers 200 either way; the message says whether it worked.
		self.assertEqual(frappe.local.response.get("message"), "success", frappe.local.response.get("error"))
		self.assertEqual(
			rostered_dates(employee),
			[getdate(d) for d in ("2030-03-02", "2030-03-03", "2030-03-04", "2030-03-05")],
		)

	def test_skipped_message_names_the_leave_and_dates(self):
		employee = self.employees[0]
		leave = insert_leave(employee, "2030-03-04", "2030-03-06", "msg")
		rows = [{"employee": employee.name, "date": str(add_days(WINDOW_START, i))} for i in range(7)]

		kept, skipped = drop_leave_dates(rows)
		message = leave_skipped_message(skipped)

		self.assertEqual(len(kept), 4)
		self.assertIn(leave.name, message)
		self.assertIn("04-03-2030 to 06-03-2030", message)
		self.assertIn(employee.name, message)


class TestFormatDateRuns(FrappeTestCase):
	def test_runs_and_single_days(self):
		days = [getdate(d) for d in ("2030-03-01", "2030-03-02", "2030-03-03", "2030-03-05")]
		self.assertEqual(format_date_runs(days), "01-03-2030 to 03-03-2030, 05-03-2030")

	def test_single_day(self):
		self.assertEqual(format_date_runs([getdate("2030-03-01")]), "01-03-2030")
