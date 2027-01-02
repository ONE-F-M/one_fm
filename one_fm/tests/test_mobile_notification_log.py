# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""Leave events are saved as mobile-flagged Notification Logs."""

from unittest.mock import patch

import frappe
from frappe.desk.doctype.notification_log.notification_log import NotificationLog
from frappe.tests.utils import FrappeTestCase
from frappe.utils import nowdate

from one_fm.api import api
from one_fm.api.notification import create_mobile_notification_log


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
			self.skipTest("No Employee with a user account on this site")

		self.leave = self._insert_bare("Leave Application", f"LA-TEST-{frappe.generate_hash(length=8)}", {
			"employee": self.employee.name,
			"company": self.employee.company,
			"from_date": nowdate(),
			"to_date": nowdate(),
			"status": "Open",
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

	def test_employee_without_user_saves_nothing_and_raises_nothing(self):
		create_mobile_notification_log("Subject", "Message", None, self.leave)
		create_mobile_notification_log("Subject", "Message", "", self.leave)
		self.assertEqual(self._logs(self.leave), [])

	def test_failing_insert_is_logged_and_raises_nothing(self):
		errors_before = self._error_count()
		with patch.object(NotificationLog, "insert", side_effect=Exception("insert failed")):
			create_mobile_notification_log("Subject", "Message", self.employee.user_id, self.leave)
		self.assertEqual(self._error_count(), errors_before + 1)
		self.assertEqual(self._logs(self.leave), [])
