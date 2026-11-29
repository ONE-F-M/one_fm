# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""WI-004817: the Server Scripts the Leave Cancellation Lifecycle process runs.

The script bodies live in corrected/WI-004817/scripts/ and move between sites with the process
export. These tests run those very files the way the Processa engine does, and
test_site_scripts_match_the_files catches a site copy that has drifted from the reviewed one.
"""

import os
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

VALIDATE = "Validate Leave Cancellation"
APPLY = "Apply Leave Cancellation Updates"
SCRIPT_NAMES = (VALIDATE, APPLY)
REASON_OK = "12345678901"  # 11 characters


def script_body(script_name):
	path = os.path.join(frappe.get_app_path("one_fm"), "..", "corrected", "WI-004817", "scripts", script_name + ".py")
	with open(path, encoding="utf-8") as script_file:
		return script_file.read()


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": "Leave Application",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	with patch("frappe.msgprint"):
		exec(script_body(script_name), namespace)
	return result


def leave(**kw):
	values = {
		"doctype": "Leave Application",
		"name": "HR-LAP-PROCESSA-TEST-1",
		"workflow_state": "Approved",
		"status": "Approved",
		"custom_is_paid": 0,
		"custom_reason_for_cancel": REASON_OK,
		"modified_by": "requester@example.com",
	}
	values.update(kw)
	return frappe._dict(values)


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_the_files(self):
		for name in SCRIPT_NAMES:
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), script_body(name).strip(), name)


class TestValidateLeaveCancellation(FrappeTestCase):
	def valid(self, doc, roles=("Employee",), movement=False, **task_data):
		with patch("frappe.db.exists", return_value=movement), patch("frappe.get_roles", return_value=list(roles)):
			return run(VALIDATE, doc, **task_data)["step_valid"]

	def test_ten_character_reason_is_refused(self):
		self.assertFalse(self.valid(leave(custom_reason_for_cancel="1234567890")))

	def test_eleven_character_reason_is_accepted(self):
		self.assertTrue(self.valid(leave(custom_reason_for_cancel=REASON_OK)))

	def test_empty_or_blank_reason_is_refused(self):
		for reason in (None, "", "            "):
			self.assertFalse(self.valid(leave(custom_reason_for_cancel=reason)), repr(reason))

	def test_paid_leave_is_refused_for_a_non_system_manager(self):
		self.assertFalse(self.valid(leave(custom_is_paid=1), roles=("Employee", "HR Manager")))

	def test_paid_leave_is_accepted_for_a_system_manager(self):
		self.assertTrue(self.valid(leave(custom_is_paid=1), roles=("System Manager",)))

	def test_unpaid_leave_needs_no_special_role(self):
		self.assertTrue(self.valid(leave(custom_is_paid=0), roles=("Employee",)))

	def test_roles_are_those_of_the_requester_not_the_session_user(self):
		with patch("frappe.db.exists", return_value=False), patch("frappe.get_roles", return_value=["System Manager"]) as get_roles:
			run(VALIDATE, leave(custom_is_paid=1), requester="boss@example.com")
		get_roles.assert_called_once_with("boss@example.com")

	def test_linked_open_accommodation_leave_movement_is_refused(self):
		doc = leave()
		with patch("frappe.db.exists", return_value="ALM-1") as exists, patch("frappe.get_roles", return_value=["System Manager"]):
			self.assertFalse(run(VALIDATE, doc)["step_valid"])
		exists.assert_called_once_with("Accommodation Leave Movement", {"leave_application": doc.name, "docstatus": ["!=", 2]})

	def test_no_linked_movement_is_accepted(self):
		self.assertTrue(self.valid(leave(), movement=False))


def fake_get_doc(fake):
	"""A frappe.get_doc that hands back `fake` for the two doctypes the script loads and the real
	thing for everything else (System Settings and friends must never be cached as a mock)."""
	real = frappe.get_doc

	def get_doc(*args, **kwargs):
		if args and args[0] in ("Employee", "Leave Application"):
			return fake
		return real(*args, **kwargs)

	return get_doc


class TestApplyLeaveCancellationUpdates(FrappeTestCase):
	def apply(self, doc, runs=1):
		state = {"done": False}

		def exists(doctype, filters=None, *a, **k):
			return state["done"] if doctype == "Comment" else False

		def add_comment(*a, **k):
			state["done"] = True

		doc.add_comment = add_comment
		attendance_doc = MagicMock()
		with patch("frappe.db.exists", side_effect=exists), patch("frappe.db.get_value", return_value=None), \
				patch("frappe.db.set_value"), patch("frappe.get_value", return_value=None), \
				patch("frappe.get_doc", side_effect=fake_get_doc(attendance_doc)), patch("frappe.render_template", return_value=""), \
				patch("frappe.enqueue") as enqueue, patch("one_fm.processor.sendemail") as sendemail:
			for _ in range(runs):
				run(APPLY, doc)
		return attendance_doc, enqueue, sendemail

	def cancelled_leave(self):
		return leave(
			status="Cancelled", employee="EMP-1", employee_name="A B", leave_type="Annual Leave",
			from_date="2099-01-01", to_date="2099-01-05", modified="2099-01-01 10:00:00",
			leave_approver="approver@example.com", custom_reliever_=None,
		)

	def test_updates_run_once_when_retried(self):
		attendance_doc, enqueue, sendemail = self.apply(self.cancelled_leave(), runs=2)
		attendance_doc.cancel_attendance.assert_called_once()
		sendemail.assert_called_once()
		# out-of-office and calendar entry, once each
		self.assertEqual(enqueue.call_count, 2)

	def test_a_failure_leaves_the_run_unmarked_so_retry_repeats_it(self):
		doc = self.cancelled_leave()
		with patch("frappe.db.exists", return_value=False), patch("frappe.db.get_value", return_value=None), \
				patch("frappe.db.set_value"), patch("frappe.get_doc", side_effect=fake_get_doc(MagicMock())), \
				patch("frappe.get_value", return_value=None), patch("frappe.render_template", return_value=""), \
				patch("frappe.enqueue"), patch("one_fm.processor.sendemail", side_effect=frappe.ValidationError("x")):
			doc.add_comment = MagicMock()
			self.assertRaises(frappe.ValidationError, run, APPLY, doc)
		doc.add_comment.assert_not_called()


class TestLeaveApplicationOverrideIsSlim(FrappeTestCase):
	def test_cancel_side_effects_left_the_override(self):
		from one_fm.overrides import leave_application as module

		cls = module.LeaveApplicationOverride
		for name in ("before_cancel", "validate_no_active_accommodation_movement", "validate_cancel"):
			self.assertNotIn(name, cls.__dict__, name)
		self.assertFalse(hasattr(module, "send_leave_cancellation_email_to_leave_approver"))

	def test_on_cancel_only_reverses_the_ledger(self):
		from one_fm.overrides.leave_application import LeaveApplicationOverride

		doc = frappe.new_doc("Leave Application")
		with patch.object(LeaveApplicationOverride, "create_leave_ledger_entry") as ledger, \
				patch("frappe.enqueue") as enqueue, patch("frappe.db.set_value") as set_value:
			doc.on_cancel()
		ledger.assert_called_once_with(submit=False)
		enqueue.assert_not_called()
		set_value.assert_not_called()


class TestWorkflowActionMasters(FrappeTestCase):
	def test_patch_creates_resubmit_and_withdraw(self):
		from one_fm.patches.v15_0.add_leave_cancellation_workflow_actions import execute

		execute()
		execute()  # safe to run twice
		for action in ("Resubmit", "Withdraw"):
			self.assertTrue(frappe.db.exists("Workflow Action Master", action), action)
