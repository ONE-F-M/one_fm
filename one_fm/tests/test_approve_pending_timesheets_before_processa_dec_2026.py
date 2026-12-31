from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0 import approve_pending_timesheets_before_processa_dec_2026 as patch_module

NAME = patch_module.TIMESHEETS[0]


class FakeTimesheet:
	"""Stands in for a pending Timesheet; reload() applies what the approval did."""

	doctype = "Timesheet"

	def __init__(self, approved_after=True, **fields):
		self.name = NAME
		self.owner = "employee@example.com"
		self.employee = "HR-EMP-TEST"
		self.start_date = "2026-12-30"
		self.docstatus = 0
		self.workflow_state = "Pending Approval"
		self.__dict__.update(fields)
		self.approved_after = approved_after
		self.comments = []

	def reload(self):
		if self.approved_after:
			self.docstatus = 1
			self.workflow_state = "Approved"

	def add_comment(self, comment_type, text):
		self.comments.append(text)


class TestApprovePendingTimesheetsBeforeProcessa(FrappeTestCase):
	def setUp(self):
		patch.object(frappe.db, "commit").start()
		patch.object(frappe.db, "rollback").start()
		self.addCleanup(patch.stopall)

	def run_approve_one(self, doc, instance=None, waiting=(), complete=True, present=True):
		with (
			patch.object(frappe.db, "exists", return_value=True),
			patch.object(frappe, "get_doc", return_value=doc),
			patch.object(patch_module, "waiting_tasks", return_value=list(waiting)),
			patch.object(patch_module, "attendance_is_present", return_value=present),
			patch.object(patch_module, "process_status", return_value="Errored"),
			patch("one_fm.grd.processa.active_instance", return_value=instance),
			patch("one_fm.grd.processa.complete_action", return_value=complete) as complete_action,
			patch("processa.api.instances.start_process") as start_process,
		):
			return patch_module.approve_one(NAME), start_process, complete_action

	def test_patch_lists_the_three_timesheets_of_30_december(self):
		self.assertEqual(len(set(patch_module.TIMESHEETS)), 3)
		for name in patch_module.TIMESHEETS:
			self.assertTrue(name.startswith("TMS-2026-12-30-"), name)

	def test_patch_is_registered_once(self):
		import os

		path = os.path.join(os.path.dirname(os.path.dirname(patch_module.__file__)), "..", "patches.txt")
		with open(path) as f:
			entries = [line.split("#")[0].strip() for line in f]
		self.assertEqual(entries.count(patch_module.__name__), 1)

	def test_a_timesheet_without_process_is_started_submitted_and_approved(self):
		doc = FakeTimesheet()
		outcome, start_process, complete_action = self.run_approve_one(doc, waiting=[patch_module.SUBMIT_TASK])
		self.assertEqual(outcome, "approved")
		start_process.assert_called_once()
		args = start_process.call_args.args
		self.assertEqual(args[:3], (patch_module.MODEL, "Timesheet", NAME))
		self.assertEqual(frappe.parse_json(args[3])["triggered_by"], doc.owner)
		self.assertEqual(
			[(c.args[1], c.kwargs["task_name"]) for c in complete_action.call_args_list],
			[("Submit", patch_module.SUBMIT_TASK), ("Approve", patch_module.REVIEW_TASK)],
		)
		self.assertEqual(doc.comments, [patch_module.COMMENT])

	def test_an_existing_process_waiting_on_review_is_only_approved(self):
		outcome, start_process, complete_action = self.run_approve_one(
			FakeTimesheet(), instance="INST-1", waiting=[patch_module.REVIEW_TASK]
		)
		self.assertEqual(outcome, "approved")
		start_process.assert_not_called()
		self.assertEqual([c.args[1] for c in complete_action.call_args_list], ["Approve"])

	def test_a_timesheet_no_longer_pending_is_skipped(self):
		outcome, start_process, complete_action = self.run_approve_one(
			FakeTimesheet(docstatus=1, workflow_state="Approved")
		)
		self.assertEqual(outcome, "skipped: already Approved")
		start_process.assert_not_called()
		complete_action.assert_not_called()

	def test_no_review_task_is_reported_as_failed(self):
		doc = FakeTimesheet()
		outcome, _, _ = self.run_approve_one(doc, complete=False)
		self.assertEqual(outcome, "failed: no waiting Review Timesheet task, process Errored")
		self.assertEqual(doc.comments, [])

	def test_an_approval_that_does_not_submit_is_reported_as_failed(self):
		outcome, _, _ = self.run_approve_one(FakeTimesheet(approved_after=False))
		self.assertEqual(outcome, "failed: not approved (Pending Approval), process Errored")

	def test_approved_without_present_attendance_is_reported(self):
		outcome, _, _ = self.run_approve_one(FakeTimesheet(), present=False)
		self.assertEqual(outcome, "approved, but Attendance is not Present")

	def test_execute_runs_as_administrator_logs_each_outcome_and_restores_the_user(self):
		seen_users = []

		def approve_one(name):
			seen_users.append(frappe.session.user)
			if name == patch_module.TIMESHEETS[1]:
				raise frappe.ValidationError("boom")
			return "approved"

		user = frappe.session.user
		with (
			patch.object(frappe.db, "exists", return_value=True),
			patch.object(patch_module, "approve_one", side_effect=approve_one),
			patch.object(patch_module, "log_summary") as log_summary,
		):
			patch_module.execute()
		self.assertEqual(seen_users, ["Administrator"] * 3)
		self.assertEqual(frappe.session.user, user)
		results = log_summary.call_args.args[0]
		self.assertEqual(results["approved"], [patch_module.TIMESHEETS[0], patch_module.TIMESHEETS[2]])
		self.assertEqual(len([k for k in results if k.startswith("failed: ")]), 1)

	def test_execute_does_nothing_when_no_timesheet_is_pending(self):
		with (
			patch.object(frappe.db, "exists", return_value=False),
			patch.object(patch_module, "approve_one") as approve_one,
		):
			patch_module.execute()
		approve_one.assert_not_called()
