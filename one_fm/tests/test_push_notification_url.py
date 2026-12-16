import inspect
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.api import api, tasks
from one_fm.utils import send_push_notification


class TestPushNotificationUrl(FrappeTestCase):
	"""Every push notification carries data.url; firebase send is mocked."""

	def setUp(self):
		super().setUp()
		self.employee_row = frappe._dict(fcm_token="token-123", device_os="Android")
		patches = [
			patch("firebase_admin.messaging.send", return_value="msg-id"),
			patch.object(api, "initialize_firebase"),
			patch("frappe.db.get_value", return_value=self.employee_row),
		]
		self.send = patches[0].start()
		for p in patches[1:]:
			p.start()
		for p in patches:
			self.addCleanup(p.stop)

	def sent_data(self):
		self.assertEqual(self.send.call_count, 1)
		message = self.send.call_args[0][0]
		return message.data

	def test_default_url_is_notification(self):
		self.assertTrue(send_push_notification("HR-EMP-0001", "Title", "Body"))
		self.assertEqual(self.sent_data(), {"url": "/app/notification"})

	def test_default_url_added_to_existing_data_without_changing_keys(self):
		send_push_notification("HR-EMP-0001", "Title", "Body", data={"type": "x", "count": 3})
		self.assertEqual(self.sent_data(), {"type": "x", "count": "3", "url": "/app/notification"})

	def test_caller_url_is_kept(self):
		send_push_notification("HR-EMP-0001", "Title", "Body", data={"url": "/custom"})
		self.assertEqual(self.sent_data()["url"], "/custom")

	def test_leave_application_url(self):
		api.push_notification_rest_api_for_leave_application("HR-EMP-0001", "Leave", "Approved", "HR-LAP-2026-00001")
		self.assertEqual(self.sent_data()["url"], "/app/leave-application/HR-LAP-2026-00001")

	def test_checkin_rest_url(self):
		api.push_notification_rest_api_for_checkin("HR-EMP-0001", "Check in", "Reminder", "true", "false", "false")
		self.assertEqual(self.sent_data()["url"], "/app/employee-checkin")

	def test_checkin_url_with_buttons(self):
		api.push_notification_for_checkin("HR-EMP-0001", "Check in", "Reminder", "true", "false", "false")
		data = self.sent_data()
		self.assertEqual(data["url"], "/app/employee-checkin")
		self.assertEqual(data["showButtonCheckIn"], "true")
		self.assertEqual(data["showButtonCheckOut"], "false")
		self.assertEqual(data["showButtonArrivingLate"], "false")

	def test_tasks_reminder_email_links_to_app_employee_checkin(self):
		for fn in (
			tasks.send_checkin_hourly_reminder,
			tasks.notify_checkin_checkout_final_reminder,
			tasks.initiate_checkin_notification,
		):
			source = inspect.getsource(fn)
			self.assertIn("https://mobile.one-fm.com/app/employee-checkin", source)
			self.assertNotIn("https://mobile.one-fm.com/checkin", source)
