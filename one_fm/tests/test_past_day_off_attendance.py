# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt
"""An Assign Day Off approved for a past day must leave that day as Day Off, not Absent."""
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides.attendance import AttendanceOverride
from one_fm.overrides.shift_request import assign_day_off, mark_past_day_off_attendance


class TestPastDayOffAttendance(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")
		# Employee after_insert commits, so the fixture is made once, before any test data exists, and reused
		cls.employee = frappe.db.get_value("Employee", {"employee_number": "TEST-EMP-001"}, "name")
		if cls.company and not cls.employee:
			employee = frappe.get_doc({
				"doctype": "Employee",
				"employee_number": "TEST-EMP-001",
				"first_name": "Test",
				"last_name": "Employee",
				"gender": "Male",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2020-01-01",
				"company": cls.company,
				"status": "Active",
			})
			employee.flags.ignore_mandatory = True
			employee.insert(ignore_permissions=True)
			cls.employee = employee.name
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		if not self.company:
			self.skipTest("No Company available")
		# A day that fails is only logged in production; here it must fail the test instead
		log_error = patch("one_fm.overrides.shift_request.frappe.log_error", side_effect=AssertionError("day failed"))
		log_error.start()
		self.addCleanup(log_error.stop)

	def make_attendance(self, date, status="Absent", submit=True):
		attendance = frappe.get_doc({
			"doctype": "Attendance",
			"employee": self.employee,
			"attendance_date": date,
			"status": status,
			"company": self.company,
			"roster_type": "Basic",
			"working_hours": 12 if status == "Present" else 0,
		})
		attendance.insert(ignore_permissions=True)
		if submit:
			attendance.submit()
		return attendance

	def day_off_request(self, from_date, to_date):
		return frappe._dict(name="TEST-SHR-0001", employee=self.employee, from_date=from_date, to_date=to_date)

	def day_status(self, date, field="status"):
		return frappe.db.get_value("Attendance", {
			"employee": self.employee, "attendance_date": date, "roster_type": "Basic", "docstatus": 1,
		}, field)

	def test_switches_absent_to_day_off(self):
		attendance = self.make_attendance("2024-03-01")
		mark_past_day_off_attendance(self.day_off_request("2024-03-01", "2024-03-01"))
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Day Off")
		self.assertTrue(frappe.db.exists("Comment", {
			"reference_doctype": "Attendance", "reference_name": attendance.name, "comment_type": "Comment",
		}))

	def test_creates_missing_attendance_for_every_day(self):
		mark_past_day_off_attendance(self.day_off_request("2024-03-02", "2024-03-03"))
		self.assertEqual(self.day_status("2024-03-02"), "Day Off")
		self.assertEqual(self.day_status("2024-03-03"), "Day Off")

	def test_keeps_present(self):
		attendance = self.make_attendance("2024-03-04", status="Present")
		mark_past_day_off_attendance(self.day_off_request("2024-03-04", "2024-03-04"))
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Present")

	def test_leaves_draft_absent(self):
		attendance = self.make_attendance("2024-03-05", submit=False)
		mark_past_day_off_attendance(self.day_off_request("2024-03-05", "2024-03-05"))
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Absent")

	def test_leaves_day_with_attendance_check(self):
		attendance = self.make_attendance("2024-03-06")
		frappe.get_doc({
			"doctype": "Attendance Check",
			"employee": self.employee,
			"date": "2024-03-06",
			"attendance_status": "Day Off",
			"roster_type": "Basic",
			"justification": "Other",
			"other_reason": "Test",
			"workflow_state": "Pending Approval",
		}).insert(ignore_permissions=True)
		mark_past_day_off_attendance(self.day_off_request("2024-03-06", "2024-03-06"))
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Absent")

	def test_leaves_day_with_submitted_salary_slip(self):
		attendance = self.make_attendance("2024-04-07")
		salary_slip = frappe.get_doc({
			"doctype": "Salary Slip",
			"employee": self.employee,
			"company": self.company,
			"posting_date": "2024-04-30",
			"start_date": "2024-04-01",
			"end_date": "2024-04-30",
			"docstatus": 1,
		})
		salary_slip.name = "TEST-SAL-SLIP-0001"
		salary_slip.db_insert()
		mark_past_day_off_attendance(self.day_off_request("2024-04-07", "2024-04-07"))
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Absent")

	def test_failed_day_is_logged_and_does_not_block_approval(self):
		def fail(*args, **kwargs):
			frappe.msgprint("boom")
			raise frappe.ValidationError("boom")

		with patch("one_fm.overrides.shift_request._mark_day_off_attendance", side_effect=fail), \
				patch("one_fm.overrides.shift_request.frappe.log_error") as log_error:
			messages_before = len(frappe.local.message_log)
			mark_past_day_off_attendance(self.day_off_request("2024-03-08", "2024-03-09"))
		self.assertEqual(log_error.call_count, 2)
		self.assertEqual(len(frappe.local.message_log), messages_before)

	def test_today_and_future_days_are_not_touched(self):
		today = frappe.utils.getdate()
		mark_past_day_off_attendance(self.day_off_request(today, frappe.utils.add_days(today, 1)))
		self.assertFalse(self.day_status(today))

	def test_created_day_off_is_never_day_off_ot(self):
		# after_insert copies day_off_ot from the schedule through the linked assignment
		with patch.object(AttendanceOverride, "set_day_off_ot", lambda self: self.db_set("day_off_ot", 1)):
			mark_past_day_off_attendance(self.day_off_request("2024-03-11", "2024-03-11"))
		self.assertEqual(self.day_status("2024-03-11", "day_off_ot"), 0)

	def test_switched_day_off_is_never_day_off_ot(self):
		attendance = self.make_attendance("2024-03-10")
		attendance.db_set("day_off_ot", 1)
		mark_past_day_off_attendance(self.day_off_request("2024-03-10", "2024-03-10"))
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "day_off_ot"), 0)

	def test_approving_assign_day_off_marks_the_past_day(self):
		# Only the attendance step is real: schedule writes and the closing commit are stubbed
		with patch("one_fm.overrides.shift_request.frappe.get_list", return_value=[]), \
				patch("one_fm.overrides.shift_request.frappe.new_doc", return_value=MagicMock()), \
				patch.object(frappe.db, "commit"):
			assign_day_off(self.day_off_request("2024-03-12", "2024-03-12"))
		self.assertEqual(self.day_status("2024-03-12"), "Day Off")
