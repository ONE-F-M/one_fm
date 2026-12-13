"""The mobile API that lets an employee cancel their own approved, unpaid leave."""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.api.v1 import leave_application as api

CANCELLATION = "processa.processa_engine.instances.cancellation"
REASON = "My travel plans changed, so I no longer need it."


def _leave(employee="HR-EMP-OWN", docstatus=1, status="Approved", paid=0):
	leave = MagicMock()
	leave.name = "HR-LAP-TEST-1"
	leave.employee = employee
	leave.docstatus = docstatus
	leave.status = status
	leave.custom_is_paid = paid
	return leave


class TestLeaveCancelApi(FrappeTestCase):
	def _cancel(
		self, leave, reason=REASON, movement=False, pending=None, status_after="Cancelled", request=None
	):
		def exists(doctype, filters=None, *args, **kwargs):
			if doctype == "Accommodation Leave Movement":
				return movement
			return True

		request = request or MagicMock()
		frappe.local.response = frappe._dict()
		with (
			patch.object(frappe.db, "exists", side_effect=exists),
			patch.object(frappe, "get_doc", return_value=leave),
			patch.object(api, "get_own_employee", return_value=frappe._dict(name="HR-EMP-OWN")),
			patch(f"{CANCELLATION}.pending_cancellation", return_value=pending),
			patch(f"{CANCELLATION}.request_cancellation", request),
			patch.object(frappe.db, "get_value", return_value=status_after),
			patch.object(frappe.db, "rollback") as rollback,
		):
			api.cancel_leave_application(leave.name, reason)
		return frappe.local.response, request, rollback

	def test_cancels_own_approved_leave(self):
		leave = _leave()
		result, request, rollback = self._cancel(leave)

		self.assertEqual(result["status_code"], 200)
		self.assertEqual(result["data"]["status"], "Cancelled")
		leave.check_permission.assert_called_once_with("cancel")
		leave.db_set.assert_called_once_with("custom_reason_for_cancel", REASON)
		request.assert_called_once_with("Leave Application", leave.name)
		rollback.assert_not_called()

	def test_other_employees_leave_is_forbidden(self):
		result, request, _ = self._cancel(_leave(employee="HR-EMP-OTHER"))

		self.assertEqual(result["status_code"], 403)
		request.assert_not_called()

	def test_paid_leave_is_refused(self):
		leave = _leave(paid=1)
		result, request, _ = self._cancel(leave)

		self.assertEqual(result["status_code"], 400)
		self.assertIn("paid", result["error"])
		request.assert_not_called()
		leave.db_set.assert_not_called()

	def test_leave_with_accommodation_movement_is_refused(self):
		result, request, _ = self._cancel(_leave(), movement=True)

		self.assertEqual(result["status_code"], 400)
		request.assert_not_called()

	def test_pending_leave_is_refused(self):
		result, request, _ = self._cancel(_leave(docstatus=0, status="Open"))

		self.assertEqual(result["status_code"], 400)
		request.assert_not_called()

	def test_cancel_already_in_progress_is_refused(self):
		result, request, _ = self._cancel(_leave(), pending="INST-1")

		self.assertEqual(result["status_code"], 400)
		request.assert_not_called()

	def test_short_reason_is_refused(self):
		leave = _leave()
		result, request, _ = self._cancel(leave, reason=" too short ")

		self.assertEqual(result["status_code"], 400)
		request.assert_not_called()
		leave.db_set.assert_not_called()

	def test_failed_request_rolls_back(self):
		request = MagicMock(side_effect=frappe.ValidationError("A cancellation is already pending."))
		result, _, rollback = self._cancel(_leave(), request=request)

		self.assertEqual(result["status_code"], 400)
		self.assertIn("already pending", result["error"])
		rollback.assert_called_once()

	def test_leave_the_process_did_not_cancel_rolls_back(self):
		result, _, rollback = self._cancel(_leave(), status_after="Approved")

		self.assertEqual(result["status_code"], 400)
		rollback.assert_called_once()


class TestEmployeeCancelPermission(FrappeTestCase):
	def test_patch_gives_employee_cancel_on_leave_application(self):
		from one_fm.patches.v15_0.let_employees_cancel_own_leave import execute

		frappe.db.set_value(
			"Custom DocPerm",
			{"parent": "Leave Application", "role": "Employee", "permlevel": 0, "if_owner": 0},
			"cancel",
			0,
		)
		execute()

		self.assertEqual(
			frappe.db.get_value(
				"Custom DocPerm",
				{"parent": "Leave Application", "role": "Employee", "permlevel": 0, "if_owner": 0},
				"cancel",
			),
			1,
		)


class TestLeaveApplicationLinkIndexes(FrappeTestCase):
	def test_links_checked_on_cancel_are_indexed(self):
		from one_fm.patches.v15_0.index_leave_application_links import execute

		execute()
		frappe.reload_doc("operations", "doctype", "employee_schedule", force=True)

		for doctype, fieldname in (
			("Attendance", "leave_application"),
			("Shift Assignment", "custom_leave_application"),
			("Employee Schedule", "leave_application"),
		):
			self.assertTrue(frappe.get_meta(doctype).get_field(fieldname).search_index, doctype)
			self.assertTrue(frappe.db.get_column_index(f"tab{doctype}", fieldname), doctype)
