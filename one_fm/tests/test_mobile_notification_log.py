# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-004914: leave and shift request events are saved as mobile-flagged Notification Logs."""

from unittest.mock import patch

import frappe
from frappe.desk.doctype.notification_log.notification_log import NotificationLog
from frappe.tests.utils import FrappeTestCase
from frappe.utils import nowdate

from one_fm.api import api
from one_fm.api.notification import create_mobile_notification_log
from one_fm.overrides import shift_request as shift_request_override


class TestMobileNotificationLog(FrappeTestCase):
	def setUp(self):
		super().setUp()
		self.employee = frappe.db.get_value(
			"Employee",
			{"user_id": ["is", "set"]},
			["name", "user_id", "company"],
			as_dict=True,
		)
		if not self.employee:
			from one_fm.tests.utils import make_employee

			emp = make_employee("wi004914_employee@example.com")
			self.employee = frappe._dict(name=emp.name, user_id=emp.user_id, company=emp.company)

		self.leave = self._insert_bare("Leave Application", "LA-WI004914-TEST", {
			"employee": self.employee.name,
			"company": self.employee.company,
			"from_date": nowdate(),
			"to_date": nowdate(),
			"status": "Open",
		})
		self.shift_request = self._insert_bare("Shift Request", "SR-WI004914-TEST", {
			"employee": self.employee.name,
			"company": self.employee.company,
			"from_date": nowdate(),
			"to_date": nowdate(),
			"status": "Draft",
			"workflow_state": "Approved",
		})

	def _insert_bare(self, doctype, name, values):
		"""Insert a row without validation or workflow; only the link target is needed."""
		doc = frappe.get_doc({"doctype": doctype, **values})
		doc.name = name
		doc.db_insert()
		return frappe.get_doc(doctype, name)

	def _logs(self, doc, user=None):
		filters = {"document_type": doc.doctype, "document_name": doc.name}
		if user:
			filters["for_user"] = user
		return frappe.get_all("Notification Log", filters=filters, fields=["name", "one_fm_mobile_app", "for_user"])

	def _error_count(self):
		return frappe.db.count("Error Log", {"method": "Mobile notification log"})

	def _push_leave(self):
		with patch.object(api, "initialize_firebase"), patch("firebase_admin.messaging.send", return_value="id"):
			return api.push_notification_rest_api_for_leave_application(
				self.employee.name, "Leave approved", "Your leave was approved.", self.leave.name
			)

	def test_leave_push_saves_linked_mobile_log(self):
		self._push_leave()
		logs = self._logs(self.leave, self.employee.user_id)
		self.assertEqual(len(logs), 1)
		self.assertEqual(logs[0].one_fm_mobile_app, 1)

	def test_approved_shift_request_saves_linked_mobile_log(self):
		with patch.object(shift_request_override, "workflow_approve_reject"):
			shift_request_override.on_update(self.shift_request, "on_update")
		logs = self._logs(self.shift_request, self.employee.user_id)
		self.assertEqual(len(logs), 1)
		self.assertEqual(logs[0].one_fm_mobile_app, 1)

	def test_employee_without_user_saves_nothing_and_raises_nothing(self):
		create_mobile_notification_log("Subject", "Message", None, self.leave)
		create_mobile_notification_log("Subject", "Message", "", self.leave)
		with patch.object(shift_request_override, "workflow_approve_reject"), patch.object(
			shift_request_override, "get_employee_user_id", return_value=None
		):
			shift_request_override.on_update(self.shift_request, "on_update")
		self.assertEqual(self._logs(self.leave), [])
		self.assertEqual(self._logs(self.shift_request), [])

	def test_failing_insert_is_logged_and_shift_request_update_goes_through(self):
		errors_before = self._error_count()
		with patch.object(shift_request_override, "workflow_approve_reject"), patch.object(
			NotificationLog, "insert", side_effect=Exception("insert failed")
		):
			shift_request_override.on_update(self.shift_request, "on_update")
		self.assertEqual(self._error_count(), errors_before + 1)
		self.assertEqual(self._logs(self.shift_request), [])
