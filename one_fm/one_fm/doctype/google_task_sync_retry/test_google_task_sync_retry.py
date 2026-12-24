# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import now_datetime

from one_fm.one_fm.doctype.google_task_sync_retry import google_task_sync_retry as retry

SERVICE = "one_fm.overrides.todo.get_google_task_service"


class FakeHttpError(Exception):
	def __init__(self, status):
		super().__init__(f"HTTP {status}")
		self.resp = type("Resp", (), {"status": status})()


class FakeTasks:
	"""Enough of the Google Tasks API for these tests; fail_with holds errors to raise, in order."""

	def __init__(self):
		self.store, self.calls, self.fail_with = {}, [], []

	def tasks(self):
		return self

	def _run(self, name, fn):
		self.calls.append(name)

		class Request:
			def execute(inner):
				if self.fail_with:
					raise self.fail_with.pop(0)
				return fn()

		return Request()

	def insert(self, tasklist, body):
		def do():
			task_id = f"gid{len(self.store) + 1}"
			self.store[task_id] = {**body, "id": task_id}
			return self.store[task_id]

		return self._run("insert", do)

	def get(self, tasklist, task):
		def do():
			if task not in self.store:
				raise FakeHttpError(404)
			return dict(self.store[task])

		return self._run("get", do)

	def update(self, tasklist, task, body):
		return self._run("update", lambda: self.store.__setitem__(task, body) or body)

	def delete(self, tasklist, task):
		def do():
			if task not in self.store:
				raise FakeHttpError(404)
			del self.store[task]
			return {}

		return self._run("delete", do)


def make_todo(status="Open", task_id=None):
	todo = frappe.get_doc(
		{
			"doctype": "ToDo",
			"description": "Google Task retry test",
			"status": status,
			"allocated_to": "Administrator",
			"custom_google_task_id": task_id,
			"custom_google_task_title": "Retry test",
		}
	)
	# db_insert skips the ToDo hooks and the Processa maps, so only the retry code runs.
	todo.set_new_name()
	todo.set_user_and_timestamp()
	todo.db_insert()
	return todo


class TestGoogleTaskSyncRetry(FrappeTestCase):
	def setUp(self):
		self.google = FakeTasks()
		patcher = patch(SERVICE, return_value=self.google)
		patcher.start()
		self.addCleanup(patcher.stop)
		commit = patch.object(frappe.db, "commit")  # keep everything inside the test transaction
		commit.start()
		self.addCleanup(commit.stop)

	def pending(self, todo, action):
		return frappe.get_all(
			"Google Task Sync Retry",
			filters={"todo": todo, "action": action, "status": "Pending"},
			fields=["name", "attempts", "last_error", "next_retry_on"],
		)

	def make_due(self, name):
		frappe.db.set_value("Google Task Sync Retry", name, "next_retry_on", now_datetime() - timedelta(minutes=1))

	def test_only_service_errors_are_retryable(self):
		for status in (500, 503, 429):
			self.assertTrue(retry.is_retryable(FakeHttpError(status)), status)
		for status in (400, 401, 403, 404):
			self.assertFalse(retry.is_retryable(FakeHttpError(status)), status)
		self.assertTrue(retry.is_retryable(TimeoutError()))
		self.assertTrue(retry.is_retryable(ConnectionResetError()))
		self.assertFalse(retry.is_retryable(ValueError("bad body")))

	def test_a_real_error_is_not_queued(self):
		todo = make_todo(task_id="gid-x")
		self.assertFalse(retry.queue_retry(todo, "Update", FakeHttpError(404)))
		self.assertFalse(self.pending(todo.name, "Update"))

	def test_outage_is_queued_once_with_a_log(self):
		todo = make_todo(task_id="gid-x")
		before = now_datetime()
		self.assertTrue(retry.queue_retry(todo.name, "Update", FakeHttpError(503)))
		self.assertTrue(retry.queue_retry(todo, "Update", FakeHttpError(502)))
		rows = self.pending(todo.name, "Update")
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0].attempts, 0)
		self.assertIn("502", rows[0].last_error)
		self.assertGreaterEqual(rows[0].next_retry_on, before + timedelta(minutes=4))
		self.assertTrue(
			frappe.db.exists("Error Log", {"reference_doctype": "Google Task Sync Retry", "reference_name": rows[0].name})
		)

	def test_delete_replaces_pending_update(self):
		todo = make_todo(task_id="gid-x")
		retry.queue_retry(todo, "Update", FakeHttpError(503))
		retry.queue_retry(todo, "Delete", FakeHttpError(503))
		self.assertFalse(self.pending(todo.name, "Update"))
		self.assertEqual(len(self.pending(todo.name, "Delete")), 1)

	def test_update_retry_pushes_the_current_status(self):
		self.google.store["gid1"] = {"id": "gid1", "title": "old", "status": "needsAction"}
		todo = make_todo(status="Closed", task_id="gid1")
		retry.queue_retry(todo, "Update", FakeHttpError(503))
		row = self.pending(todo.name, "Update")[0].name
		self.make_due(row)
		retry.process_due_retries()
		self.assertEqual(frappe.db.get_value("Google Task Sync Retry", row, "status"), "Done")
		self.assertEqual(self.google.store["gid1"]["status"], "completed")
		self.assertEqual(self.google.store["gid1"]["title"], "Retry test")

	def test_update_retry_of_cancelled_todo_deletes_the_task(self):
		self.google.store["gid1"] = {"id": "gid1", "status": "needsAction"}
		todo = make_todo(status="Cancelled", task_id="gid1")
		retry.queue_retry(todo, "Update", TimeoutError())
		row = self.pending(todo.name, "Update")[0].name
		self.make_due(row)
		retry.process_due_retries()
		self.assertNotIn("gid1", self.google.store)
		self.assertIsNone(frappe.db.get_value("ToDo", todo.name, "custom_google_task_id"))

	def test_rows_not_yet_due_are_left_alone(self):
		todo = make_todo(task_id="gid1")
		retry.queue_retry(todo, "Update", FakeHttpError(503))
		retry.process_due_retries()
		self.assertEqual(self.google.calls, [])
		self.assertEqual(self.pending(todo.name, "Update")[0].attempts, 0)

	def test_backoff_grows_then_gives_up_as_failed(self):
		self.google.store["gid1"] = {"id": "gid1"}
		todo = make_todo(task_id="gid1")
		retry.queue_retry(todo, "Update", FakeHttpError(503))
		row = self.pending(todo.name, "Update")[0].name
		for attempt in range(1, retry.MAX_ATTEMPTS + 1):
			self.google.fail_with = [FakeHttpError(503)]
			self.make_due(row)
			start = now_datetime()
			retry.process_due_retries()
			doc = frappe.get_doc("Google Task Sync Retry", row)
			self.assertEqual(doc.attempts, attempt)
			if attempt < retry.MAX_ATTEMPTS:
				self.assertEqual(doc.status, "Pending")
				wait = (doc.next_retry_on - start).total_seconds() / 60
				self.assertAlmostEqual(wait, retry.FIRST_DELAY_MINUTES * 2**attempt, delta=1)
		self.assertEqual(doc.status, "Failed")
		self.assertIn("503", doc.last_error)

	def test_delete_retry_treats_already_gone_as_done(self):
		todo = make_todo(task_id="gid-gone")
		retry.queue_retry(todo, "Delete", FakeHttpError(503))
		row = self.pending(todo.name, "Delete")[0].name
		self.make_due(row)
		retry.process_due_retries()
		self.assertEqual(frappe.db.get_value("Google Task Sync Retry", row, "status"), "Done")

	def test_delete_retry_works_after_the_todo_is_deleted(self):
		self.google.store["gid1"] = {"id": "gid1"}
		todo = make_todo(task_id="gid1")
		retry.queue_retry(todo, "Delete", FakeHttpError(503))
		frappe.db.delete("ToDo", {"name": todo.name})
		row = self.pending(todo.name, "Delete")[0].name
		self.make_due(row)
		retry.process_due_retries()
		self.assertNotIn("gid1", self.google.store)
		self.assertEqual(frappe.db.get_value("Google Task Sync Retry", row, "status"), "Done")

	def test_create_retry_only_for_open_todo_without_task(self):
		open_todo = make_todo()
		closed_todo = make_todo(status="Closed")
		for todo in (open_todo, closed_todo):
			retry.queue_retry(todo, "Create", FakeHttpError(503))
			self.make_due(self.pending(todo.name, "Create")[0].name)
		retry.process_due_retries()
		self.assertTrue(frappe.db.get_value("ToDo", open_todo.name, "custom_google_task_id"))
		self.assertIsNone(frappe.db.get_value("ToDo", closed_todo.name, "custom_google_task_id"))
		self.assertEqual(self.google.calls.count("insert"), 1)

	def test_missing_credentials_fail_without_retrying(self):
		todo = make_todo(task_id="gid1")
		retry.queue_retry(todo, "Update", FakeHttpError(503))
		row = self.pending(todo.name, "Update")[0].name
		self.make_due(row)
		with patch(SERVICE, return_value=None):
			retry.process_due_retries()
		doc = frappe.get_doc("Google Task Sync Retry", row)
		self.assertEqual((doc.status, doc.attempts), ("Failed", 1))
