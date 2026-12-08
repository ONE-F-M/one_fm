# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-005258: the Roster board and the Roster Post Actions checker count a filled post alike.

The board counted every Employee Schedule row for the role, so a man on approved leave
still read as filling the post (3 of 2, over filled), while the checker dropped him (2 of
2, or not filled). Both now count by employee_schedule.get_post_filling_schedules /
exclude_absent_employees.

Each test date has every post covered by a present Working employee, plus one extra
schedule that must not count: On Leave attendance, Not Returned from Leave, an OJT link,
a Day Off row, and an unworked (Pending DSOT Approval) shift. The right answer is
"exactly filled" everywhere: the board shows N, and the checker raises no document.

Rows are written straight to the tables in a 2030 window and rolled back after each test.
"""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, get_datetime, getdate, now

from one_fm.one_fm.doctype.roster_post_actions.roster_post_actions import create_roster_post_actions
from one_fm.one_fm.page.roster.employee_map import PostMap
from one_fm.one_fm.page.roster.test_roster_leave_filter import (
	find_employees,
	find_operations_role,
	insert_on_leave_attendance,
)
from one_fm.operations.doctype.employee_schedule.employee_schedule import (
	PENDING_DSOT,
	get_post_filling_schedules,
	has_workflow_state_column,
)

# The checker looks from tomorrow to the end of next month, so "today" is 1 March 2030.
TODAY = "2030-03-01"
LEAVE_DAY = "2030-03-02"
NRFL_DAY = "2030-03-03"
OJT_DAY = "2030-03-04"
DAY_OFF_DAY = "2030-03-05"
UNWORKED_DAY = "2030-03-06"
TEST_DAYS = (LEAVE_DAY, NRFL_DAY, OJT_DAY, DAY_OFF_DAY, UNWORKED_DAY)
EXTRAS = 5


class TestPostFillCount(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.role = find_operations_role(require_contract=True)
		if not cls.role:
			raise unittest.SkipTest("No contracted Operations Role with 1 to 3 active posts on this site")
		cls.employees = find_employees(len(cls.role.posts) + EXTRAS)
		if not cls.employees:
			raise unittest.SkipTest("Not enough active employees on this site")

	def setUp(self):
		frappe.set_user("Administrator")
		self.patches = [
			patch.object(frappe.db, "commit"),
			patch.object(frappe, "enqueue"),
		]
		for p in self.patches:
			p.start()

		self.planned = len(self.role.posts)
		self.present = self.employees[: self.planned]
		extras = self.employees[self.planned:]
		self.on_leave, self.not_returned, self.trainee, self.day_off, self.unworked = extras

		for day in TEST_DAYS:
			for post in self.role.posts:
				self.insert_post_schedule(post, day)
			for employee in self.present:
				self.insert_schedule(employee, day)

		self.insert_schedule(self.on_leave, LEAVE_DAY)
		insert_on_leave_attendance(self.on_leave, LEAVE_DAY, "fill")

		self.insert_schedule(self.not_returned, NRFL_DAY)
		frappe.db.set_value("Employee", self.not_returned.name, "status", "Not Returned from Leave")

		self.insert_schedule(self.trainee, OJT_DAY, on_the_job_training="TEST-WI5258-OJT")
		self.insert_schedule(self.day_off, DAY_OFF_DAY, employee_availability="Day Off")

		if has_workflow_state_column():
			self.insert_schedule(self.unworked, UNWORKED_DAY, workflow_state=PENDING_DSOT)

	def tearDown(self):
		for p in self.patches:
			p.stop()
		frappe.db.rollback()

	def insert_post_schedule(self, post, day):
		frappe.get_doc({
			"doctype": "Post Schedule",
			"name": f"TEST-WI5258-PS-{post}-{day}",
			"post": post,
			"operations_role": self.role.operations_role,
			"post_abbrv": self.role.post_abbrv,
			"shift": self.role.shift,
			"site": self.role.site,
			"project": self.role.project,
			"date": day,
			"post_status": "Planned",
			"creation": now(),
			"modified": now(),
		}).db_insert()

	def insert_schedule(self, employee, day, **values):
		row = {
			"doctype": "Employee Schedule",
			"name": f"{day}_{employee.name}_Basic",
			"employee": employee.name,
			"employee_name": employee.employee_name,
			"date": day,
			"shift": self.role.shift,
			"site": self.role.site,
			"project": self.role.project,
			"operations_role": self.role.operations_role,
			"post_abbrv": self.role.post_abbrv,
			"roster_type": "Basic",
			"employee_availability": "Working",
			"start_datetime": get_datetime(f"{day} 08:00:00"),
			"end_datetime": get_datetime(f"{day} 16:00:00"),
			"creation": now(),
			"modified": now(),
		}
		row.update(values)
		frappe.get_doc(row).db_insert()

	def filled_by_helper(self, day):
		return len(get_post_filling_schedules(
			{"operations_role": self.role.operations_role, "date": day}, ["name"]
		))

	def filled_on_board(self):
		post_map = PostMap(
			start=LEAVE_DAY,
			end=UNWORKED_DAY,
			operations_roles_list=[frappe._dict(
				operations_role=self.role.operations_role, post_abbrv=self.role.post_abbrv
			)],
			filters={"shift": self.role.shift},
		)
		rows = post_map.template[0]["data"]
		return {row["date"]: row["post_count"] for row in rows}

	def checker_documents(self):
		with patch("frappe.utils.data.now_datetime", return_value=get_datetime(f"{TODAY} 06:15:00")):
			create_roster_post_actions()
		return frappe.get_all(
			"Roster Post Actions",
			filters={
				"operations_role": self.role.operations_role,
				"operations_shift": self.role.shift,
				"start_date": add_days(TODAY, 1),
			},
			pluck="name",
		)

	def days_to_check(self):
		return TEST_DAYS if has_workflow_state_column() else TEST_DAYS[:-1]

	def test_helper_counts_only_present_working_staff(self):
		for day in self.days_to_check():
			with self.subTest(day=day):
				self.assertEqual(self.filled_by_helper(day), self.planned)

	def test_board_matches_the_helper(self):
		board = self.filled_on_board()
		for day in self.days_to_check():
			with self.subTest(day=day):
				self.assertEqual(board[day], self.planned)

	def test_checker_raises_nothing_when_posts_are_exactly_filled(self):
		self.assertEqual(self.checker_documents(), [])

	def test_checker_still_reports_a_real_over_fill(self):
		"""Guard against a rule that hides everything: a present extra must still count."""
		extra = self.unworked
		frappe.db.delete("Employee Schedule", {"name": f"{UNWORKED_DAY}_{extra.name}_Basic"})
		self.insert_schedule(extra, UNWORKED_DAY)

		documents = self.checker_documents()

		self.assertEqual(len(documents), 1)
		over_filled = frappe.get_doc("Roster Post Actions", documents[0]).operations_roles_over_filled
		self.assertEqual([(str(r.date), r.quantity) for r in over_filled], [(UNWORKED_DAY, 1)])
		self.assertEqual(self.filled_on_board()[UNWORKED_DAY], self.planned + 1)
