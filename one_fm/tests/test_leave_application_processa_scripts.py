"""Tests for the WI-005038 move of the Leave Application lifecycle into Processa.

They need no Leave Application data: the Processa calls are mocked, so run them
with --skip-before-tests and never against a shared database.
"""
import importlib
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides import leave_application as leave_override
from one_fm.overrides.leave_application import LeaveApplicationOverride
from one_fm.one_fm import hr_utils


MOVED_METHODS = (
	"custom_notify_employee", "notify_employee", "enqueue_notification_method", "is_app_user",
	"notify_leave_approver", "send_leave_details_email_to_employee", "send_proposed_date_email",
	"approve_attendance_check", "clear_employee_schedules", "close_todo", "close_shifts",
	"unlink_attendance_check", "close_leave_acknowledgement_if_below_threshold",
)


class TestLeaveApplicationProcessaScripts(FrappeTestCase):
	def test_moved_methods_are_gone_from_override(self):
		for name in MOVED_METHODS:
			self.assertFalse(
				name in LeaveApplicationOverride.__dict__,
				"{0} should now be a Processa Server Script task".format(name),
			)
		self.assertFalse(hasattr(leave_override, "ReassignDutiesToReliever"))
		self.assertFalse(hasattr(leave_override, "ReassignDocumentToLeaveApplicant"))

	def test_kept_methods_remain(self):
		for name in ("update_attendance", "after_insert", "on_update", "on_submit"):
			self.assertIn(name, LeaveApplicationOverride.__dict__)

	def test_utils_functions_removed(self):
		utils = importlib.import_module("one_fm.utils")
		self.assertFalse(hasattr(utils, "leave_appillication_on_submit"))
		self.assertFalse(hasattr(utils, "update_employee_hajj_status"))

	def test_hooks_no_longer_reference_removed_code(self):
		hooks = frappe.get_hooks("doc_events").get("Leave Application", {})
		self.assertNotIn("on_submit", hooks)
		cron = frappe.get_hooks("scheduler_events").get("cron", {})
		self.assertNotIn(
			"one_fm.api.doc_methods.payroll_entry.notify_for_open_leave_application",
			cron.get("00 08 * * *", []),
		)
		self.assertIn("one_fm.tasks.one_fm.daily.notify_for_employee_docs_expiry", cron.get("00 08 * * *", []))

	def test_reset_status_on_amend_sets_rejected(self):
		doc = frappe._dict(amended_from=None, status="Open", workflow_state="Rejected", custom_reason_for_cancel="")
		LeaveApplicationOverride.reset_status_on_amend(doc)
		self.assertEqual(doc.status, "Rejected")

	def test_close_leaves_completes_forward_tasks_until_approved(self):
		states = iter(["Open", "Pending Approver", "Approved", "Approved", "Approved"])
		completed = []

		def fake_complete(leave):
			completed.append(leave)
			return "Approve"

		seen_flag = []

		def fake_get_value(doctype, name, field):
			seen_flag.append(frappe.flags.get("approve_leave_without_attachment"))
			return next(states)

		with patch.object(leave_override, "complete_forward_task", side_effect=fake_complete), \
			patch("frappe.db.get_value", side_effect=fake_get_value), \
			patch("frappe.db.commit"), patch("frappe.db.rollback"):
			leave_override.close_leaves(["LEAVE-1"])

		self.assertEqual(len(completed), 2)
		# the flag is set while the loop runs and cleared again afterwards
		self.assertTrue(all(seen_flag))
		self.assertFalse(frappe.flags.get("approve_leave_without_attachment"))

	def test_close_leaves_reports_leave_with_no_waiting_task(self):
		with patch.object(leave_override, "complete_forward_task", return_value=None), \
			patch("frappe.db.get_value", return_value="Open"), \
			patch("frappe.db.commit"), patch("frappe.db.rollback"), \
			patch("frappe.new_doc") as new_doc:
			leave_override.close_leaves(["LEAVE-1"], user="Administrator")
		self.assertIn("not approved", new_doc.return_value.email_content)

	def test_fix_sick_leave_enqueues_above_five(self):
		names = frappe.as_json(["L{0}".format(i) for i in range(6)])
		with patch("frappe.enqueue") as enqueue, patch.object(leave_override, "close_leaves") as close:
			leave_override.fix_sick_leave(names)
		enqueue.assert_called_once()
		close.assert_not_called()

	def test_fix_sick_leave_runs_inline_up_to_five(self):
		names = frappe.as_json(["L{0}".format(i) for i in range(5)])
		with patch("frappe.enqueue") as enqueue, patch.object(leave_override, "close_leaves") as close:
			leave_override.fix_sick_leave(names)
		close.assert_called_once()
		enqueue.assert_not_called()

	def test_proof_document_check_skipped_when_flag_set(self):
		doc = frappe._dict(leave_type="Annual Leave", proof_documents=[])
		frappe.flags.approve_leave_without_attachment = True
		try:
			# returns early, before touching Leave Type or proof documents
			with patch("frappe.db.get_value") as get_value:
				hr_utils.validate_leave_proof_document_requirement(doc, "validate")
			get_value.assert_not_called()
		finally:
			frappe.flags.approve_leave_without_attachment = False

	def test_patch_disables_rules_and_workflow(self):
		patch_module = importlib.import_module(
			"one_fm.patches.v15_0.disable_leave_application_workflow_and_assignment_rules"
		)
		self.assertEqual(len(patch_module.LEAVE_APPLICATION_ASSIGNMENT_RULES), 6)
