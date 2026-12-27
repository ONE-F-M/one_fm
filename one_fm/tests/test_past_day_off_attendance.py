# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt
"""An Assign Day Off approved for a past day must leave that day as Day Off, not Absent."""
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides.attendance import AttendanceOverride
from one_fm.overrides.shift_request import _day_settled_elsewhere, mark_past_day_off_attendance


class TestPastDayOffAttendance(FrappeTestCase):
	def setUp(self):
		super().setUp()
		self.company = frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")
		if not self.company:
			self.skipTest("No Company available")

		if frappe.db.exists("Employee", "TEST-EMP-001"):
			self.employee = "TEST-EMP-001"
		else:
			employee = frappe.get_doc({
				"doctype": "Employee",
				"employee_number": "TEST-EMP-001",
				"first_name": "Test",
				"last_name": "Employee",
				"gender": "Male",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2020-01-01",
				"company": self.company,
				"status": "Active",
			})
			employee.flags.ignore_mandatory = True
			employee.insert(ignore_permissions=True)
			self.employee = employee.name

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
		name = frappe.db.get_value("Shift Request", {}, "name")
		if not name:
			self.skipTest("No Shift Request to reference")
		return frappe._dict(name=name, employee=self.employee, from_date=from_date, to_date=to_date)

	def day_status(self, date, field="status"):
		return frappe.db.get_value("Attendance", {
			"employee": self.employee, "attendance_date": date, "roster_type": "Basic", "docstatus": 1,
		}, field)

	def test_switches_absent_to_day_off(self):
		attendance = self.make_attendance("2024-03-01")
		mark_past_day_off_attendance(self.day_off_request("2024-03-01", "2024-03-01"), {})
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Day Off")
		self.assertTrue(frappe.db.exists("Comment", {
			"reference_doctype": "Attendance", "reference_name": attendance.name, "comment_type": "Comment",
		}))

	def test_creates_missing_attendance_for_every_day(self):
		mark_past_day_off_attendance(self.day_off_request("2024-03-02", "2024-03-03"), {})
		self.assertEqual(self.day_status("2024-03-02"), "Day Off")
		self.assertEqual(self.day_status("2024-03-03"), "Day Off")

	def test_keeps_present(self):
		attendance = self.make_attendance("2024-03-04", status="Present")
		mark_past_day_off_attendance(self.day_off_request("2024-03-04", "2024-03-04"), {})
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Present")

	def test_leaves_draft_absent(self):
		attendance = self.make_attendance("2024-03-05", submit=False)
		mark_past_day_off_attendance(self.day_off_request("2024-03-05", "2024-03-05"), {})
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
		mark_past_day_off_attendance(self.day_off_request("2024-03-06", "2024-03-06"), {})
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Absent")

	def test_leaves_day_with_submitted_salary_slip(self):
		with patch("frappe.db.exists", side_effect=lambda doctype, filters=None, **kwargs: doctype == "Salary Slip"):
			self.assertTrue(_day_settled_elsewhere(self.employee, "2024-03-07"))

	def test_day_off_earns_no_holiday_pay(self):
		with patch("one_fm.one_fm.utils.get_holidays_for_employee", return_value=[frappe._dict(description="Test Holiday")]), \
				patch("one_fm.one_fm.utils.create_additional_salary_from_attendance") as additional_salary:
			mark_past_day_off_attendance(self.day_off_request("2024-03-08", "2024-03-08"), {})
		additional_salary.assert_not_called()
		self.assertEqual(self.day_status("2024-03-08"), "Day Off")

	def test_created_day_off_is_never_day_off_ot(self):
		# after_insert copies day_off_ot from the schedule through the linked assignment
		with patch.object(AttendanceOverride, "set_day_off_ot", lambda self: self.db_set("day_off_ot", 1)):
			mark_past_day_off_attendance(self.day_off_request("2024-03-09", "2024-03-09"), {})
		self.assertEqual(self.day_status("2024-03-09", "day_off_ot"), 0)

	def test_switched_day_off_is_never_day_off_ot(self):
		attendance = self.make_attendance("2024-03-10")
		attendance.db_set("day_off_ot", 1)
		mark_past_day_off_attendance(self.day_off_request("2024-03-10", "2024-03-10"), {})
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "day_off_ot"), 0)
