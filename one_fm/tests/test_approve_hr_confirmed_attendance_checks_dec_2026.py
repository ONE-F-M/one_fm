from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0 import approve_hr_confirmed_attendance_checks_dec_2026 as patch_module

NAME = patch_module.ATTENDANCE_CHECKS[0]


class FakeCheck:
	"""Stands in for a pending Attendance Check; reload() applies what the approval did."""

	doctype = "Attendance Check"

	def __init__(self, docstatus_after_approve=1, **fields):
		self.name = NAME
		self.docstatus = 0
		self.workflow_state = "Pending Approval"
		self.employee = "HR-EMP-TEST"
		self.date = "2026-12-24"
		self.roster_type = "Basic"
		self.shift_assignment = "HR-SHA-TEST"
		self.attendance_status = ""
		self.__dict__.update(fields)
		self.docstatus_after_approve = docstatus_after_approve
		self.db_set_calls = []
		self.comments = []
		self.update_employee_checkin_records = MagicMock()
		self.mark_attendance = MagicMock()

	def db_set(self, values, update_modified=True):
		self.db_set_calls.append((values, update_modified))
		for key, value in values.items():
			setattr(self, key, value)

	def reload(self):
		self.docstatus = self.docstatus_after_approve

	def add_comment(self, comment_type, text):
		self.comments.append(text)


class TestApproveHrConfirmedAttendanceChecks(FrappeTestCase):
	def setUp(self):
		self.commit = patch.object(frappe.db, "commit").start()
		self.rollback = patch.object(frappe.db, "rollback").start()
		self.addCleanup(patch.stopall)

	def run_approve_one(self, doc, complete=True, present=(True,), skip=None):
		with (
			patch.object(frappe.db, "exists", return_value=True),
			patch.object(frappe, "get_doc", return_value=doc),
			patch.object(patch_module, "skip_reason", return_value=skip),
			patch.object(patch_module, "attendance_is_present", side_effect=list(present)),
			patch.object(frappe.db, "get_value", return_value="Errored"),
			patch("one_fm.grd.processa.complete_action", return_value=complete) as complete_action,
		):
			return patch_module.approve_one(NAME), complete_action

	def test_patch_lists_the_137_checks_once_each(self):
		self.assertEqual(len(patch_module.ATTENDANCE_CHECKS), 137)
		self.assertEqual(len(set(patch_module.ATTENDANCE_CHECKS)), 137)
		for name in patch_module.ATTENDANCE_CHECKS:
			self.assertTrue(name.startswith("HR-AC-") and name.endswith("_Basic"), name)
			self.assertTrue("_2026-12-2" in name, name)

	def test_execute_only_queues_the_first_job(self):
		with (
			patch.object(frappe.db, "exists", return_value=True),
			patch("frappe.utils.background_jobs.get_redis_conn"),
			patch.object(frappe, "enqueue") as enqueue,
		):
			patch_module.execute()
		enqueue.assert_called_once()
		kwargs = enqueue.call_args.kwargs
		self.assertEqual(enqueue.call_args.args[0], patch_module.JOB_METHOD)
		self.assertEqual(kwargs["index"], 0)
		self.assertEqual(kwargs["queue"], "default")
		self.assertTrue(kwargs["enqueue_after_commit"])

	def test_execute_does_nothing_when_no_check_is_pending(self):
		with patch.object(frappe.db, "exists", return_value=False), patch.object(frappe, "enqueue") as enqueue:
			patch_module.execute()
		enqueue.assert_not_called()

	def test_queue_down_logs_and_never_runs_inline_or_raises(self):
		with (
			patch("frappe.utils.background_jobs.get_redis_conn", side_effect=ConnectionError("down")),
			patch.object(frappe, "enqueue") as enqueue,
			patch.object(frappe, "log_error") as log_error,
		):
			patch_module.enqueue_next(5, {})
		enqueue.assert_not_called()
		self.assertIn("index 5", log_error.call_args.kwargs["message"])

	def test_queue_overloaded_does_not_break_migrate(self):
		with (
			patch("frappe.utils.background_jobs.get_redis_conn"),
			patch.object(frappe, "enqueue", side_effect=frappe.QueueOverloaded("full")),
			patch.object(frappe, "log_error") as log_error,
		):
			patch_module.enqueue_next(0, {})
		log_error.assert_called_once()

	def test_job_records_outcome_and_queues_the_next_check(self):
		with (
			patch.object(patch_module, "approve_one", return_value="approved"),
			patch.object(patch_module, "enqueue_next") as enqueue_next,
		):
			patch_module.approve_next(index=3, results={"approved": ["X"]})
		enqueue_next.assert_called_once_with(4, {"approved": ["X", patch_module.ATTENDANCE_CHECKS[3]]})

	def test_job_failure_rolls_back_and_the_chain_goes_on(self):
		with (
			patch.object(patch_module, "approve_one", side_effect=frappe.ValidationError("boom")),
			patch.object(patch_module, "enqueue_next") as enqueue_next,
		):
			patch_module.approve_next(index=0, results={})
		self.rollback.assert_called()
		index, results = enqueue_next.call_args.args
		self.assertEqual(index, 1)
		self.assertEqual(list(results), ["failed: frappe.exceptions.ValidationError: boom"])

	def test_last_job_writes_the_summary_and_stops(self):
		with (
			patch.object(patch_module, "enqueue_next") as enqueue_next,
			patch.object(frappe, "log_error") as log_error,
		):
			patch_module.approve_next(index=len(patch_module.ATTENDANCE_CHECKS), results={"approved": ["A", "B"]})
		enqueue_next.assert_not_called()
		self.assertEqual(log_error.call_args.kwargs["title"], patch_module.SUMMARY_TITLE)
		self.assertIn("approved: 2", log_error.call_args.kwargs["message"])

	def test_approve_sets_present_and_completes_the_processa_task(self):
		doc = FakeCheck()
		outcome, complete_action = self.run_approve_one(doc)
		self.assertEqual(outcome, "approved")
		self.assertEqual(
			doc.db_set_calls,
			[({"attendance_status": "Present", "justification": "Other", "other_reason": patch_module.REASON}, False)],
		)
		complete_action.assert_called_once_with(doc, "Approve", task_name="Approve Attendance Check")
		doc.mark_attendance.assert_not_called()
		self.assertEqual(len(doc.comments), 1)

	def test_half_done_approval_is_repaired(self):
		doc = FakeCheck()
		outcome, _ = self.run_approve_one(doc, present=(False, True))
		self.assertEqual(outcome, "approved and Attendance repaired")
		doc.update_employee_checkin_records.assert_called_once()
		doc.mark_attendance.assert_called_once()

	def test_attendance_still_not_present_after_repair_is_reported(self):
		doc = FakeCheck()
		outcome, _ = self.run_approve_one(doc, present=(False, False))
		self.assertEqual(outcome, "failed: approved but Attendance is not Present")

	def test_not_submitted_rolls_back_and_reports_the_process_status(self):
		doc = FakeCheck(docstatus_after_approve=0)
		outcome, _ = self.run_approve_one(doc)
		self.assertEqual(outcome, "failed: not submitted, process Errored")
		self.rollback.assert_called()
		self.assertEqual(doc.comments, [])

	def test_no_waiting_task_rolls_back(self):
		doc = FakeCheck()
		outcome, _ = self.run_approve_one(doc, complete=False)
		self.assertEqual(outcome, "failed: no waiting Approve task")
		self.rollback.assert_called()

	def test_already_handled_check_is_left_alone(self):
		doc = FakeCheck(docstatus=1, workflow_state="Approved")
		outcome, complete_action = self.run_approve_one(doc)
		self.assertEqual(outcome, "skipped: already Approved")
		self.assertEqual(doc.db_set_calls, [])
		complete_action.assert_not_called()

	def test_guard_skips_without_touching_the_check(self):
		doc = FakeCheck()
		outcome, complete_action = self.run_approve_one(doc, skip="on leave HR-LAP-1")
		self.assertEqual(outcome, "skipped: on leave HR-LAP-1")
		self.assertEqual(doc.db_set_calls, [])
		complete_action.assert_not_called()

	def test_skip_reasons(self):
		def reason(doc, leave=None, statuses=()):
			with (
				patch.object(frappe.db, "get_value", return_value=leave),
				patch.object(frappe, "get_all", return_value=list(statuses)),
			):
				return patch_module.skip_reason(doc)

		self.assertIsNone(reason(FakeCheck(), statuses=["Absent"]))
		self.assertIsNone(reason(FakeCheck()))
		self.assertEqual(reason(FakeCheck(shift_assignment="")), "no Shift Assignment")
		self.assertEqual(reason(FakeCheck(roster_type="Over-Time")), "roster type Over-Time")
		self.assertEqual(reason(FakeCheck(), leave="HR-LAP-1"), "on leave HR-LAP-1")
		self.assertEqual(reason(FakeCheck(), statuses=["Absent", "Day Off"]), "Attendance already Day Off")
