"""Tests for the relay-drop requeue (WI-005234).

When Google's SMTP relay drops connections, Frappe marks the Email Queue row
Error after its retry limit and never sends it again. ``requeue_relay_dropped_emails``
(hourly) resets such rows to Not Sent; ``report_relay_dropped_emails`` (daily)
writes one Error Log summary.

Email Queue rows are inserted straight through ``frappe.qb`` so that the
``after_insert`` hook (which enqueues a flush) is not fired and so that
``creation``/``modified`` can be set to a chosen time. Neither job commits
(the background job runner does), so every change is rolled back in tearDown.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, add_to_date, get_datetime, now_datetime, today

from one_fm.events.email_queue import report_relay_dropped_emails, requeue_relay_dropped_emails

RELAY_ERROR = (
	"Invalid Outgoing Mail Server or Port: Connection unexpectedly closed"
)
OTHER_ERROR = "Invalid recipient address: user@invalid.example"


def _insert_email_queue(status, error, created, modified, retry=3):
	"""Insert one Email Queue row with explicit creation / modified times."""
	name = frappe.generate_hash(length=10)
	email_queue = frappe.qb.DocType("Email Queue")
	(
		frappe.qb.into(email_queue)
		.columns(
			"name",
			"creation",
			"modified",
			"modified_by",
			"owner",
			"docstatus",
			"idx",
			"status",
			"error",
			"retry",
			"sender",
			"message",
		)
		.insert(
			name,
			created,
			modified,
			"Administrator",
			"Administrator",
			0,
			0,
			status,
			error,
			retry,
			"notifications@one-fm.com",
			"test message",
		)
	).run()
	return name


class TestRequeueRelayDroppedEmails(FrappeTestCase):
	def setUp(self):
		super().setUp()
		# Remove any relay-drop rows already on the site so only this test's
		# rows are in play. Rolled back in tearDown.
		email_queue = frappe.qb.DocType("Email Queue")
		frappe.qb.from_(email_queue).delete().where(
			email_queue.error.like("%Connection unexpectedly closed%")
		).run()
		self.now = now_datetime()

	def tearDown(self):
		frappe.db.rollback()
		super().tearDown()

	def _row(self, name):
		return frappe.db.get_value("Email Queue", name, ["status", "retry", "error"], as_dict=True)

	def _run_requeue(self):
		requeue_relay_dropped_emails()

	def test_relay_drop_row_is_reset_to_not_sent(self):
		name = _insert_email_queue(
			"Error",
			RELAY_ERROR,
			add_to_date(self.now, hours=-2),
			add_to_date(self.now, hours=-1),
		)

		self._run_requeue()

		row = self._row(name)
		self.assertEqual(row.status, "Not Sent")
		self.assertEqual(row.retry, 0)
		# The error text is kept for the audit trail.
		self.assertEqual(row.error, RELAY_ERROR)

	def test_other_error_is_unchanged(self):
		name = _insert_email_queue(
			"Error",
			OTHER_ERROR,
			add_to_date(self.now, hours=-2),
			add_to_date(self.now, hours=-1),
		)

		self._run_requeue()

		row = self._row(name)
		self.assertEqual(row.status, "Error")
		self.assertEqual(row.retry, 3)

	def test_row_created_seven_hours_ago_is_unchanged(self):
		name = _insert_email_queue(
			"Error",
			RELAY_ERROR,
			add_to_date(self.now, hours=-7),
			add_to_date(self.now, hours=-1),
		)

		self._run_requeue()

		row = self._row(name)
		self.assertEqual(row.status, "Error")
		self.assertEqual(row.retry, 3)

	def test_row_modified_ten_minutes_ago_is_unchanged(self):
		name = _insert_email_queue(
			"Error",
			RELAY_ERROR,
			add_to_date(self.now, hours=-2),
			add_to_date(self.now, minutes=-10),
		)

		self._run_requeue()

		row = self._row(name)
		self.assertEqual(row.status, "Error")
		self.assertEqual(row.retry, 3)

	def test_sent_row_is_unchanged(self):
		name = _insert_email_queue(
			"Sent",
			RELAY_ERROR,
			add_to_date(self.now, hours=-2),
			add_to_date(self.now, hours=-1),
			retry=1,
		)

		self._run_requeue()

		row = self._row(name)
		self.assertEqual(row.status, "Sent")
		self.assertEqual(row.retry, 1)


class TestReportRelayDroppedEmails(FrappeTestCase):
	def setUp(self):
		super().setUp()
		email_queue = frappe.qb.DocType("Email Queue")
		frappe.qb.from_(email_queue).delete().where(
			email_queue.error.like("%Connection unexpectedly closed%")
		).run()
		self.yesterday = add_days(today(), -1)
		self.title = f"Email relay drop summary {self.yesterday}"
		frappe.db.delete("Error Log", {"method": self.title})
		# Midday yesterday, safely inside the previous calendar day.
		self.yesterday_noon = add_to_date(get_datetime(self.yesterday), hours=12)

	def tearDown(self):
		frappe.db.rollback()
		super().tearDown()

	def test_summary_has_correct_counts(self):
		for status, count in (("Sent", 3), ("Error", 2)):
			for _ in range(count):
				_insert_email_queue(status, RELAY_ERROR, self.yesterday_noon, self.yesterday_noon)
		# None of these belong in the counts: other error, wrong day, other status.
		_insert_email_queue("Error", OTHER_ERROR, self.yesterday_noon, self.yesterday_noon)
		_insert_email_queue(
			"Error", RELAY_ERROR, add_to_date(self.yesterday_noon, days=-1), self.yesterday_noon
		)
		_insert_email_queue("Error", RELAY_ERROR, now_datetime(), now_datetime())
		_insert_email_queue("Not Sent", RELAY_ERROR, self.yesterday_noon, self.yesterday_noon)

		report_relay_dropped_emails()

		logs = frappe.get_all("Error Log", filters={"method": self.title}, fields=["error"])
		self.assertEqual(len(logs), 1)
		self.assertIn("Recovered (status Sent): 3", logs[0].error)
		self.assertIn("Still failed (status Error): 2", logs[0].error)

	def test_no_error_log_when_nothing_to_report(self):
		# Only rows that must not be counted exist.
		_insert_email_queue("Error", OTHER_ERROR, self.yesterday_noon, self.yesterday_noon)
		_insert_email_queue("Error", RELAY_ERROR, now_datetime(), now_datetime())

		report_relay_dropped_emails()

		self.assertFalse(frappe.db.exists("Error Log", {"method": self.title}))
