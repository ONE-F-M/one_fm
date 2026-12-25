import json
from datetime import datetime
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.transportation_manifest import manifest_lock_notice as notice

SUPERVISOR = {"employee": "EMP-S1", "employee_name": "Sam Supervisor", "user": "sam@example.com"}


def _row(shift, project, attendance):
	return frappe._dict(
		operations_shift=shift,
		project=project,
		attendance_status=attendance,
		trip_name="S-401",
		trip_id="S-401",
		pickup_accommodation="ACC-1",
		stop_name="Mangaf",
	)


def _stop():
	return [
		_row("SHIFT-A", "Lulu", "Present"),
		_row("SHIFT-A", "Lulu", "Present"),
		_row("SHIFT-B", "Beta", "Absent"),
	]


def _lock(supervisors):
	doc = MagicMock()
	doc.name = "MAN-1"
	with (
		patch.object(notice, "_shift_supervisors", return_value=supervisors),
		patch.object(notice, "now_datetime", return_value=datetime(2026, 1, 1, 4, 35)),
		patch.object(notice.frappe, "has_permission", return_value=True),
		patch.object(notice.frappe.db, "get_value", return_value="Mangaf 182"),
		patch.object(notice.frappe, "get_doc") as get_doc,
	):
		result = notice.send_lock_notification(doc, _stop(), 4, "S-401")
	return doc, get_doc, result


class TestLockNotice(FrappeTestCase):
	def test_figures_count_present_and_absent(self):
		self.assertEqual(notice.stop_figures(_stop()), {"present": 2, "absent": 1})

	def test_recipients_are_one_per_supervisor_and_missing_projects_are_named(self):
		recipients, missing = notice.split_recipients(_stop(), {"SHIFT-A": SUPERVISOR})
		self.assertEqual(recipients, [SUPERVISOR])
		self.assertEqual(missing, ["Beta"])

	def test_lock_sends_to_the_supervisor_and_records_the_content(self):
		doc, get_doc, result = _lock({"SHIFT-A": SUPERVISOR})
		self.assertEqual(get_doc.call_count, 1)
		log = get_doc.call_args.args[0]
		self.assertEqual(log["for_user"], "sam@example.com")
		self.assertEqual(log["document_name"], "MAN-1")
		self.assertIn("2 present, 1 absent", log["subject"])
		self.assertIn("S-401", log["subject"])
		self.assertIn("MAN-1", log["email_content"])
		self.assertIn("locked at 04:35", log["email_content"])
		self.assertTrue(result["sent"])
		self.assertIn("Sam Supervisor", result["confirmation"])
		recorded = doc.add_comment.call_args.args
		self.assertEqual(recorded[0], "Info")
		stored = json.loads(recorded[1][len(notice.LOCK_NOTICE_MARKER):])
		self.assertEqual(stored["recipients"], [SUPERVISOR])
		self.assertEqual(stored["no_recipient_projects"], ["Beta"])

	def test_lock_with_no_supervisor_sends_nothing_but_records_the_attempt(self):
		doc, get_doc, result = _lock({})
		get_doc.assert_not_called()
		self.assertFalse(result["sent"])
		self.assertEqual(result["no_recipient_projects"], ["Beta", "Lulu"])
		self.assertIn("No supervisor is set", result["confirmation"])
		self.assertIn("Beta, Lulu", result["confirmation"])
		doc.add_comment.assert_called_once()

	def test_panel_lists_newest_first_and_filters_by_camp(self):
		records = [
			{"accommodation": "ACC-1", "manifest": "MAN-2"},
			{"accommodation": "ACC-2", "manifest": "MAN-1"},
		]
		comments = [
			frappe._dict(content=notice.LOCK_NOTICE_MARKER + json.dumps(r), creation=f"2026-01-01 10:0{i}:00")
			for i, r in enumerate(records)
		]
		with (
			patch.object(notice.frappe, "has_permission", return_value=True),
			patch.object(notice.frappe, "get_list", side_effect=[["MAN-1", "MAN-2"], comments]),
		):
			everything = notice.get_lock_notifications("2026-01-01")
		with (
			patch.object(notice.frappe, "has_permission", return_value=True),
			patch.object(notice.frappe, "get_list", side_effect=[["MAN-1", "MAN-2"], comments]),
		):
			one_camp = notice.get_lock_notifications("2026-01-01", "ACC-1")
		self.assertEqual([n["manifest"] for n in everything], ["MAN-2", "MAN-1"])
		self.assertEqual([n["manifest"] for n in one_camp], ["MAN-2"])
		self.assertEqual(everything[0]["logged_at"], "2026-01-01 10:00:00")
