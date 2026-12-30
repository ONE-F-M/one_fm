# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt
"""Approving an Attendance Check is one transaction: check, IN punch, OUT punch and Attendance."""
from unittest.mock import patch as upatch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.attendance_check.attendance_check import (
	AttendanceCheck,
	_create_attendance_check_action_doc,
)
from one_fm.patches.v15_0 import repair_approved_attendance_checks_left_absent as repair_patch

TEST_DATE = "2024-02-05"
START_TIME = "2024-02-05 08:00:00"
END_TIME = "2024-02-05 16:00:00"
SAVEPOINT = "before_approval"


class TestAttendanceCheckApproval(FrappeTestCase):
	def setUp(self):
		super().setUp()
		self.company = frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")
		if not self.company:
			self.skipTest("No Company available to run Attendance Check tests")

		suffix = frappe.generate_hash(length=8)
		holiday_list = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": f"Test Attendance Check Approval {suffix}",
				"from_date": "2024-01-01",
				"to_date": "2024-12-31",
			}
		).insert(ignore_permissions=True)

		employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"holiday_list": holiday_list.name,
				"employee_number": f"TEST-AC-{suffix}",
				"first_name": "Approval",
				"last_name": "Employee",
				"gender": "Male",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2020-01-01",
				"company": self.company,
				"status": "Active",
			}
		)
		employee.flags.ignore_mandatory = True
		employee.insert(ignore_permissions=True)
		self.employee = employee.name
		frappe.db.set_value("Employee", self.employee, "employment_type", "Full-time", update_modified=False)

	def tearDown(self):
		frappe.db.rollback()
		super().tearDown()

	def make_attendance(self):
		attendance = frappe.get_doc(
			{
				"doctype": "Attendance",
				"employee": self.employee,
				"attendance_date": TEST_DATE,
				"status": "Absent",
				"company": self.company,
				"roster_type": "Basic",
			}
		)
		attendance.insert(ignore_permissions=True)
		attendance.submit()
		return attendance

	def make_check(self, **kwargs):
		values = {
			"doctype": "Attendance Check",
			"employee": self.employee,
			"date": TEST_DATE,
			"roster_type": "Basic",
			"attendance_status": "Present",
			"justification": "Other",
			"other_reason": "Test",
			"start_time": START_TIME,
			"end_time": END_TIME,
			"attendance": self.make_attendance().name,
			"workflow_state": "Pending Approval",
		}
		values.update(kwargs)
		check = frappe.get_doc(values)
		check.insert(ignore_permissions=True)
		return check

	def approve(self, check):
		check.workflow_state = "Approved"
		check.submit()

	def insert_checkin(self, source, log_type="IN", time=START_TIME, from_attendance_check=False):
		checkin = frappe.get_doc(
			{
				"doctype": "Employee Checkin",
				"employee": self.employee,
				"time": time,
				"log_type": log_type,
				"source": source,
			}
		)
		if from_attendance_check:
			checkin.flags.from_attendance_check = True
		checkin.insert(ignore_permissions=True)
		return checkin

	def checkin_names(self, **filters):
		return frappe.get_all("Employee Checkin", filters={"employee": self.employee, **filters}, pluck="name")

	def test_failed_approval_saves_nothing(self):
		check = self.make_check()
		frappe.db.savepoint(SAVEPOINT)

		with upatch("frappe.enqueue"), upatch.object(
			AttendanceCheck, "mark_attendance", side_effect=frappe.ValidationError("Attendance update failed")
		):
			with self.assertRaises(frappe.ValidationError):
				self.approve(check)

		frappe.db.rollback(save_point=SAVEPOINT)
		self.assertEqual(frappe.db.get_value("Attendance Check", check.name, "docstatus"), 0)
		self.assertEqual(self.checkin_names(source="Attendance Check"), [])

	def test_successful_approval_end_to_end(self):
		check = self.make_check(
			justification="Out-of-site location",
			is_the_employee_physically_onsite="Yes",
			screenshot="/files/approval-evidence.png",
		)
		self.assertEqual(check.action, "Issue a New Mobile")

		with upatch("frappe.enqueue") as enqueue:
			self.approve(check)

		self.assertEqual(frappe.db.get_value("Attendance Check", check.name, "docstatus"), 1)
		self.assertEqual(len(self.checkin_names(log_type="IN", time=START_TIME, source="Attendance Check")), 1)
		self.assertEqual(len(self.checkin_names(log_type="OUT", time=END_TIME, source="Attendance Check")), 1)
		attendance = frappe.db.get_value("Attendance", check.attendance, ["status", "comment"], as_dict=True)
		self.assertEqual(attendance.status, "Present")
		self.assertEqual(attendance.comment, "Updated from Attendance Check")
		enqueued = [call.args[0] for call in enqueue.call_args_list if call.args]
		self.assertIn(_create_attendance_check_action_doc, enqueued)

	def test_flagged_punch_does_not_commit(self):
		with upatch("frappe.db.commit") as commit, upatch("frappe.enqueue") as enqueue:
			self.insert_checkin("Attendance Check", from_attendance_check=True)

		commit.assert_not_called()
		self.assertEqual(enqueue.call_count, 2)
		for call in enqueue.call_args_list:
			self.assertIs(call.kwargs.get("enqueue_after_commit"), True)

	def test_unflagged_punch_commits_once(self):
		with upatch("frappe.db.commit") as commit, upatch("frappe.enqueue") as enqueue:
			self.insert_checkin("Mobile App")

		commit.assert_called_once()
		self.assertEqual(enqueue.call_count, 2)
		for call in enqueue.call_args_list:
			self.assertNotIn("enqueue_after_commit", call.kwargs)

	def make_approved_check_left_absent(self):
		check = self.make_check()
		with upatch("frappe.enqueue"), upatch.object(AttendanceCheck, "update_employee_checkin_records"), upatch.object(
			AttendanceCheck, "mark_attendance"
		):
			self.approve(check)
		with upatch("frappe.enqueue"):
			self.insert_checkin("Attendance Check", from_attendance_check=True)
		return check

	def test_repair_patch_fixes_check_and_is_safe_to_rerun(self):
		check = self.make_approved_check_left_absent()
		self.assertEqual(frappe.db.get_value("Attendance", check.attendance, "status"), "Absent")
		self.assertEqual(self.checkin_names(log_type="OUT"), [])

		with upatch.object(repair_patch, "ATTENDANCE_CHECKS", (check.name, "HR-AC-NOT-A-CHECK")), upatch(
			"frappe.db.commit"
		) as commit, upatch("frappe.enqueue") as enqueue:
			repair_patch.execute()

			self.assertEqual(frappe.db.get_value("Attendance", check.attendance, "status"), "Present")
			self.assertEqual(len(self.checkin_names(log_type="IN")), 1)
			self.assertEqual(len(self.checkin_names(log_type="OUT", time=END_TIME)), 1)
			self.assertEqual(commit.call_count, 1)
			enqueued = [call.args[0] for call in enqueue.call_args_list if call.args]
			self.assertNotIn(_create_attendance_check_action_doc, enqueued)

			modified = frappe.db.get_value("Attendance", check.attendance, "modified")
			commit.reset_mock()
			repair_patch.execute()

			commit.assert_not_called()
			self.assertEqual(frappe.db.get_value("Attendance", check.attendance, "modified"), modified)
			self.assertEqual(len(self.checkin_names(log_type="IN")), 1)
			self.assertEqual(len(self.checkin_names(log_type="OUT")), 1)

	def test_repair_patch_rolls_back_and_logs_failed_record(self):
		check = self.make_approved_check_left_absent()

		with upatch.object(repair_patch, "ATTENDANCE_CHECKS", (check.name,)), upatch(
			"frappe.db.commit"
		) as commit, upatch("frappe.db.rollback") as rollback, upatch("frappe.log_error") as log_error, upatch(
			"frappe.enqueue"
		), upatch.object(AttendanceCheck, "mark_attendance", side_effect=ValueError("boom")):
			repair_patch.execute()

		commit.assert_not_called()
		rollback.assert_called_once()
		log_error.assert_called_once()
		self.assertIn(check.name, log_error.call_args.kwargs["title"])
