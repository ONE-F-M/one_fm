from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm import face_data_retention

MODULE = "one_fm.face_data_retention"


def employee_doc(status="Left", changed=True, enrolled=1, user_id="worker@one-fm.com"):
	doc = MagicMock(status=status, enrolled=enrolled, user_id=user_id)
	doc.name = "HR-EMP-TEST"
	doc.has_value_changed.side_effect = lambda field: changed and field == "status"
	return doc


def service_reply(error=False, status_code=200):
	reply = MagicMock(status_code=status_code)
	reply.json.return_value = {"error": error, "message": "boom" if error else "Face data deleted"}
	reply.raise_for_status.side_effect = None if status_code == 200 else Exception(f"HTTP {status_code}")
	return reply


class TestFaceDataRetention(FrappeTestCase):
	def setUp(self):
		self.employee = frappe.get_all("Employee", filters={"user_id": ["is", "set"]}, pluck="name", limit=1)[0]
		frappe.db.set_value("Employee", self.employee, {"status": "Left", "enrolled": 1})
		frappe.conf.face_recognition_service_base_url = "https://face.test/"
		frappe.conf.face_recognition_service_token = "token"

	def test_employee_set_to_left_queues_the_delete(self):
		with patch(f"{MODULE}.frappe.enqueue") as enqueue:
			face_data_retention.enqueue_on_left(employee_doc())
		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.kwargs["employee"], "HR-EMP-TEST")

	def test_no_delete_when_not_left_or_not_enrolled(self):
		with patch(f"{MODULE}.frappe.enqueue") as enqueue:
			face_data_retention.enqueue_on_left(employee_doc(status="Active"))
			face_data_retention.enqueue_on_left(employee_doc(changed=False))
			face_data_retention.enqueue_on_left(employee_doc(enrolled=0))
		enqueue.assert_not_called()

	def test_success_sends_token_and_clears_enrolled(self):
		with patch(f"{MODULE}.requests.post", return_value=service_reply()) as post:
			face_data_retention.delete_face_data(self.employee)
		self.assertEqual(post.call_args.args[0], "https://face.test/delete-user-data")
		self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer token")
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "enrolled"), 0)

	def test_failure_is_logged_and_kept_for_retry(self):
		for reply in (service_reply(status_code=500), service_reply(error=True)):
			with patch(f"{MODULE}.requests.post", return_value=reply), patch(f"{MODULE}.frappe.log_error") as log_error:
				face_data_retention.delete_face_data(self.employee)
			log_error.assert_called_once()
			self.assertEqual(frappe.db.get_value("Employee", self.employee, "enrolled"), 1)

	def test_daily_retry_sends_left_enrolled_workers(self):
		with patch(f"{MODULE}.delete_face_data") as delete:
			face_data_retention.retry_pending()
		self.assertIn(self.employee, [c.args[0] for c in delete.call_args_list])

	def test_hooks_are_registered(self):
		self.assertIn("one_fm.face_data_retention.enqueue_on_left", frappe.get_hooks("doc_events")["Employee"]["on_update"])
		self.assertIn("one_fm.face_data_retention.retry_pending", frappe.get_hooks("scheduler_events")["daily_long"])
