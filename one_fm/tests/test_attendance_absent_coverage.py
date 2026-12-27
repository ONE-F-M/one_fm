# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt
"""WI-006557 / HD 1999534: an Absent must never reach payroll unreviewed.

Covers:
- the daily mismatch query and email (approved checks that did not apply, Absents with no check),
- a Day Off approved for a past day switching or creating that day's attendance as Day Off,
- a Shift Permission IN refused when the arrival is after the shift end.
"""
from datetime import datetime, timedelta
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.attendance_check.attendance_check import (
	get_attendance_mismatches,
	notify_attendance_mismatches,
)
from one_fm.overrides.attendance import AttendanceOverride
from one_fm.overrides.shift_request import _day_settled_elsewhere, mark_past_day_off_attendance


class TestAttendanceAbsentCoverage(FrappeTestCase):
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

	def make_attendance(self, date, status="Absent"):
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
		attendance.submit()
		return attendance

	def make_check(self, date, status="Present"):
		check = frappe.get_doc({
			"doctype": "Attendance Check",
			"employee": self.employee,
			"date": date,
			"attendance_status": status,
			"roster_type": "Basic",
			"justification": "Other",
			"other_reason": "Test",
			"workflow_state": "Pending Approval",
		})
		check.insert(ignore_permissions=True)
		return check

	def approve(self, check, approved_on):
		frappe.db.set_value("Attendance Check", check.name, {
			"docstatus": 1, "workflow_state": "Approved", "modified": approved_on + " 10:00:00",
		}, update_modified=False)

	# Attendance Check approval is unchanged
	def test_mark_attendance_still_updates_existing(self):
		attendance = self.make_attendance("2024-01-10")
		check = self.make_check("2024-01-10")
		check.mark_attendance()
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Present")

	# Daily mismatch query
	def test_mismatches_find_check_approved_that_day_not_applied(self):
		self.make_attendance("2024-02-01")
		check = self.make_check("2024-02-01")
		self.approve(check, "2024-02-02")
		result = get_attendance_mismatches("2024-02-02")
		self.assertIn(check.name, [row.attendance_check for row in result["approved_not_applied"]])

	def test_mismatches_report_each_check_once(self):
		self.make_attendance("2024-02-11")
		check = self.make_check("2024-02-11")
		self.approve(check, "2024-02-12")
		for other_day in ("2024-02-11", "2024-02-13"):
			result = get_attendance_mismatches(other_day)
			self.assertNotIn(check.name, [row.attendance_check for row in result["approved_not_applied"]], other_day)

	def test_mismatches_ignore_approved_check_that_applied(self):
		self.make_attendance("2024-02-03", status="Present")
		check = self.make_check("2024-02-03")
		self.approve(check, "2024-02-04")
		result = get_attendance_mismatches("2024-02-04")
		self.assertNotIn(check.name, [row.attendance_check for row in result["approved_not_applied"]])

	def test_mismatches_ignore_leave_override(self):
		attendance = self.make_attendance("2024-02-14")
		attendance.db_set("status", "On Leave")
		check = self.make_check("2024-02-14")
		self.approve(check, "2024-02-15")
		result = get_attendance_mismatches("2024-02-15")
		self.assertNotIn(check.name, [row.attendance_check for row in result["approved_not_applied"]])

	def test_mismatches_ignore_check_not_in_approved_state(self):
		self.make_attendance("2024-02-16")
		check = self.make_check("2024-02-16")
		self.approve(check, "2024-02-17")
		frappe.db.set_value("Attendance Check", check.name, "workflow_state", "Rejected", update_modified=False)
		result = get_attendance_mismatches("2024-02-17")
		self.assertNotIn(check.name, [row.attendance_check for row in result["approved_not_applied"]])

	def test_mismatches_find_absent_without_check(self):
		attendance = self.make_attendance("2024-02-05")
		result = get_attendance_mismatches("2024-02-05")
		self.assertIn(attendance.name, [row.attendance for row in result["absent_without_check"]])

	def test_mismatches_ignore_absent_with_check(self):
		attendance = self.make_attendance("2024-02-06")
		self.make_check("2024-02-06")
		result = get_attendance_mismatches("2024-02-06")
		self.assertNotIn(attendance.name, [row.attendance for row in result["absent_without_check"]])

	def test_mismatches_cancelled_check_does_not_count(self):
		attendance = self.make_attendance("2024-02-18")
		check = self.make_check("2024-02-18")
		frappe.db.set_value("Attendance Check", check.name, "docstatus", 2, update_modified=False)
		result = get_attendance_mismatches("2024-02-18")
		self.assertIn(attendance.name, [row.attendance for row in result["absent_without_check"]])

	# Day Off approved for a past day
	def day_off_request(self, from_date, to_date):
		name = frappe.db.get_value("Shift Request", {}, "name")
		if not name:
			self.skipTest("No Shift Request to reference")
		return frappe._dict(name=name, employee=self.employee, from_date=from_date, to_date=to_date)

	def test_past_day_off_switches_absent_to_day_off(self):
		attendance = self.make_attendance("2024-03-01")
		mark_past_day_off_attendance(self.day_off_request("2024-03-01", "2024-03-01"), {})
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Day Off")

	def test_past_day_off_creates_missing_attendance(self):
		request = self.day_off_request("2024-03-02", "2024-03-03")
		mark_past_day_off_attendance(request, {})
		for date in ("2024-03-02", "2024-03-03"):
			status = frappe.db.get_value("Attendance", {
				"employee": self.employee, "attendance_date": date, "roster_type": "Basic", "docstatus": 1,
			}, "status")
			self.assertEqual(status, "Day Off", date)

	def test_past_day_off_keeps_present(self):
		attendance = self.make_attendance("2024-03-04", status="Present")
		mark_past_day_off_attendance(self.day_off_request("2024-03-04", "2024-03-04"), {})
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Present")

	def test_past_day_off_never_flagged_as_day_off_ot(self):
		# after_insert copies day_off_ot from the schedule through the linked assignment
		with patch.object(AttendanceOverride, "set_day_off_ot", lambda self: self.db_set("day_off_ot", 1)):
			mark_past_day_off_attendance(self.day_off_request("2024-03-05", "2024-03-05"), {})
		self.assertEqual(frappe.db.get_value("Attendance", {
			"employee": self.employee, "attendance_date": "2024-03-05", "docstatus": 1,
		}, "day_off_ot"), 0)

	def test_switched_day_off_clears_day_off_ot(self):
		attendance = self.make_attendance("2024-03-06")
		attendance.db_set("day_off_ot", 1)
		mark_past_day_off_attendance(self.day_off_request("2024-03-06", "2024-03-06"), {})
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "day_off_ot"), 0)

	def test_past_day_off_leaves_day_with_attendance_check(self):
		attendance = self.make_attendance("2024-03-07")
		self.make_check("2024-03-07", status="Day Off")
		mark_past_day_off_attendance(self.day_off_request("2024-03-07", "2024-03-07"), {})
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Absent")

	def test_past_day_off_leaves_closed_payroll(self):
		with patch("frappe.db.exists", side_effect=lambda doctype, filters=None, **kwargs: doctype == "Salary Slip"):
			self.assertTrue(_day_settled_elsewhere(self.employee, "2024-03-08"))

	def test_past_day_off_leaves_draft_absent(self):
		attendance = frappe.get_doc({
			"doctype": "Attendance", "employee": self.employee, "attendance_date": "2024-03-09",
			"status": "Absent", "company": self.company, "roster_type": "Basic",
		}).insert(ignore_permissions=True)
		mark_past_day_off_attendance(self.day_off_request("2024-03-09", "2024-03-09"), {})
		self.assertEqual(frappe.db.get_value("Attendance", attendance.name, "status"), "Absent")

	def test_past_day_off_earns_no_holiday_pay(self):
		with patch("one_fm.one_fm.utils.get_holidays_for_employee", return_value=[frappe._dict(description="Test Holiday")]), \
				patch("one_fm.one_fm.utils.create_additional_salary_from_attendance") as additional_salary:
			mark_past_day_off_attendance(self.day_off_request("2024-03-10", "2024-03-10"), {})
		additional_salary.assert_not_called()
		self.assertEqual(frappe.db.get_value("Attendance", {
			"employee": self.employee, "attendance_date": "2024-03-10", "docstatus": 1,
		}, "status"), "Day Off")

	def test_past_day_off_has_employment_type(self):
		# filled by the custom field's fetch_from on insert
		employment_type = frappe.db.get_value("Employment Type", {}, "name")
		if not employment_type:
			self.skipTest("No Employment Type")
		frappe.db.set_value("Employee", self.employee, "employment_type", employment_type)
		mark_past_day_off_attendance(self.day_off_request("2024-03-11", "2024-03-11"), {})
		self.assertEqual(frappe.db.get_value("Attendance", {
			"employee": self.employee, "attendance_date": "2024-03-11", "docstatus": 1,
		}, "custom_employment_type"), employment_type)

	def test_past_day_off_switch_leaves_audit_comment(self):
		attendance = self.make_attendance("2024-03-12")
		mark_past_day_off_attendance(self.day_off_request("2024-03-12", "2024-03-12"), {})
		self.assertTrue(frappe.db.exists("Comment", {
			"reference_doctype": "Attendance", "reference_name": attendance.name, "comment_type": "Comment",
		}))

	# Daily email
	def test_mismatch_email_not_sent_outside_production(self):
		self.make_attendance("2024-02-07")
		module = "one_fm.one_fm.doctype.attendance_check.attendance_check."
		with patch(module + "production_domain", return_value=0), patch(module + "sendemail") as send:
			notify_attendance_mismatches("2024-02-07")
		send.assert_not_called()

	def test_mismatch_email_sent_on_production(self):
		attendance = self.make_attendance("2024-02-08")
		attendance.db_set("comment", "<script>alert(1)</script>")
		module = "one_fm.one_fm.doctype.attendance_check.attendance_check."
		with patch(module + "production_domain", return_value=1), \
				patch(module + "fetch_attendance_manager_user", return_value="Administrator"), \
				patch(module + "sendemail") as send:
			notify_attendance_mismatches("2024-02-08")
		send.assert_called_once()
		self.assertEqual(send.call_args.kwargs["recipients"], ["Administrator"])
		self.assertNotIn("<script>", send.call_args.kwargs["message"])
		self.assertTrue(send.call_args.kwargs["is_scheduler_email"])

	# Shift Permission arrival after the shift end
	def shift_permission(self, arrival_time):
		permission = frappe.new_doc("Shift Permission")
		permission.log_type = "IN"
		permission.date = "2026-12-20"
		permission.assigned_shift = "HR-SHA-TEST"
		permission.arrival_time = arrival_time
		return permission

	def test_arrival_after_shift_end_is_refused(self):
		permission = self.shift_permission("19:37:00")
		with patch("frappe.db.get_value", return_value=datetime(2026, 12, 20, 19, 0)):
			self.assertRaises(frappe.ValidationError, permission.validate_arrival_before_shift_end)

	def test_arrival_inside_shift_is_allowed(self):
		permission = self.shift_permission("07:40:00")
		with patch("frappe.db.get_value", return_value=datetime(2026, 12, 20, 19, 0)):
			permission.validate_arrival_before_shift_end()

	def test_night_shift_arrival_before_end_is_allowed(self):
		permission = self.shift_permission("23:30:00")
		with patch("frappe.db.get_value", return_value=datetime(2026, 12, 21, 11, 0)):
			permission.validate_arrival_before_shift_end()

	def test_arrival_stored_as_timedelta_is_refused(self):
		permission = self.shift_permission(timedelta(hours=19, minutes=37))
		with patch("frappe.db.get_value", return_value=datetime(2026, 12, 20, 19, 0)):
			self.assertRaises(frappe.ValidationError, permission.validate_arrival_before_shift_end)
