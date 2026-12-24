# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

"""Retry Google Tasks actions that failed because Google was unavailable (WI-004500).

The ToDo Processa scripts call queue_retry() from their except blocks. Only service errors
(HTTP 5xx, 429, timeouts, connection failures) are queued; anything else is a real error and
is left to the script's own logging. process_due_retries() runs every 5 minutes and retries
with a growing delay until the action succeeds or MAX_ATTEMPTS is reached, then the row is
kept as Failed so nothing is dropped silently.

The retry itself repeats what the scripts do (ToDo – Update Google Task, ToDo – Delete Google
Task, GSync – Create Google Task) in Python, because by then there is no Processa step to rerun.
"""

import json
from datetime import datetime, timedelta, timezone

import frappe
from frappe.model.document import Document
from frappe.utils import getdate, now_datetime, today

MAX_ATTEMPTS = 6
FIRST_DELAY_MINUTES = 5
BATCH_SIZE = 200


class GoogleTaskSyncRetry(Document):
	pass


def is_retryable(error) -> bool:
	"""True for errors that mean Google is unavailable rather than that the request is wrong."""
	status = getattr(getattr(error, "resp", None), "status", None)
	try:
		status = int(status)
	except (TypeError, ValueError):
		status = None
	if status:
		return status >= 500 or status == 429
	if isinstance(error, (TimeoutError, ConnectionError)):
		return True
	# httplib2 raises its own error when DNS or the connection fails.
	return type(error).__name__ in ("ServerNotFoundError", "RelatedServerNotFoundError")


def _http_status(error):
	try:
		return int(getattr(getattr(error, "resp", None), "status", None))
	except (TypeError, ValueError):
		return None


def _delay(attempts: int) -> timedelta:
	"""5, 10, 20, 40, 80 minutes for attempts 0 to 4."""
	return timedelta(minutes=FIRST_DELAY_MINUTES * (2 ** attempts))


def queue_retry(todo, action: str, error) -> bool:
	"""Keep a failed Google action for a later retry. Returns False when the error is not a service outage.

	todo is a ToDo document or its name. One Pending row per ToDo and action: a second failure
	updates the row instead of adding one. A Delete cancels the ToDo's pending Create and Update.
	"""
	if action not in ("Create", "Update", "Delete") or not is_retryable(error):
		return False

	if isinstance(todo, str):
		values = frappe.db.get_value("ToDo", todo, ["allocated_to", "custom_google_task_id"], as_dict=True) or {}
		todo_name, allocated_to, task_id = todo, values.get("allocated_to"), values.get("custom_google_task_id")
	else:
		todo_name, allocated_to, task_id = todo.name, todo.allocated_to, todo.custom_google_task_id

	error_text = f"{type(error).__name__}: {error}"[:1000]

	if action == "Delete":
		for name in frappe.get_all(
			"Google Task Sync Retry",
			filters={"todo": todo_name, "status": "Pending", "action": ("in", ("Create", "Update"))},
			pluck="name",
		):
			frappe.db.set_value(
				"Google Task Sync Retry", name, {"status": "Cancelled", "last_error": "Replaced by a Delete"}
			)

	pending = frappe.db.get_value(
		"Google Task Sync Retry", {"todo": todo_name, "action": action, "status": "Pending"}
	)
	if pending:
		frappe.db.set_value("Google Task Sync Retry", pending, "last_error", error_text)
		row_name = pending
	else:
		row = frappe.get_doc(
			{
				"doctype": "Google Task Sync Retry",
				"todo": todo_name,
				"action": action,
				"allocated_to": allocated_to,
				"google_task_id": task_id,
				"status": "Pending",
				"attempts": 0,
				"next_retry_on": now_datetime() + _delay(0),
				"last_error": error_text,
			}
		)
		row.insert(ignore_permissions=True)
		row_name = row.name

	frappe.log_error(
		title=f"Google Task {action} queued for retry: {todo_name}",
		message=json.dumps(
			{
				"retry": row_name,
				"todo": todo_name,
				"action": action,
				"allocated_to": allocated_to,
				"google_task_id": task_id,
				"http_status": _http_status(error),
				"error": error_text,
			},
			indent=1,
		),
		reference_doctype="Google Task Sync Retry",
		reference_name=row_name,
	)
	return True


def process_due_retries():
	"""Scheduler, every 5 minutes: retry the Pending rows whose time has come."""
	for name in frappe.get_all(
		"Google Task Sync Retry",
		filters={"status": "Pending", "next_retry_on": ("<=", now_datetime())},
		order_by="next_retry_on asc",
		limit=BATCH_SIZE,
		pluck="name",
	):
		run_retry(name)
		# Scheduler job: commit after each row so one failing retry cannot roll back the rows
		# already sent to Google (their Google side cannot be rolled back).
		frappe.db.commit()  # nosemgrep


def run_retry(name: str):
	row = frappe.get_doc("Google Task Sync Retry", name)
	if row.status != "Pending":
		return
	row.attempts = (row.attempts or 0) + 1
	try:
		note = _perform(row)
	except Exception as e:
		row.last_error = f"{type(e).__name__}: {e}"[:1000]
		if is_retryable(e) and row.attempts < MAX_ATTEMPTS:
			row.next_retry_on = now_datetime() + _delay(row.attempts)
		else:
			row.status = "Failed"
			frappe.log_error(
				title=f"Google Task {row.action} retry failed for good: {row.todo}",
				message=frappe.get_traceback(),
				reference_doctype="Google Task Sync Retry",
				reference_name=row.name,
			)
	else:
		row.status = "Done"
		row.completed_on = now_datetime()
		row.last_error = note
	row.save(ignore_permissions=True)


class _NoService(Exception):
	"""No Google credentials for the user: a setup problem, not an outage, so it is not retried."""


def _perform(row) -> str:
	from one_fm.overrides.todo import get_google_task_service

	service = get_google_task_service(row.allocated_to)
	if not service:
		raise _NoService(f"Google Task service unavailable for {row.allocated_to}")
	exists = bool(row.todo) and frappe.db.exists("ToDo", row.todo)

	if row.action == "Delete":
		_delete_task(service, row.google_task_id)
		if exists and frappe.db.get_value("ToDo", row.todo, "custom_google_task_id") == row.google_task_id:
			frappe.db.set_value("ToDo", row.todo, "custom_google_task_id", None, update_modified=False)
		return "Google Task deleted"

	if not exists:
		return "ToDo no longer exists, nothing to do"
	doc = frappe.get_doc("ToDo", row.todo)

	if row.action == "Create":
		if doc.status != "Open":
			return f"ToDo is {doc.status}, no Google Task created"
		if doc.custom_google_task_id:
			return "ToDo already has a Google Task"
		created = service.tasks().insert(tasklist="@default", body=_task_body(doc, {})).execute()
		frappe.db.set_value("ToDo", doc.name, "custom_google_task_id", created["id"], update_modified=False)
		return "Google Task created"

	# Update
	if not doc.custom_google_task_id:
		return "ToDo has no Google Task"
	if doc.status == "Cancelled":
		_delete_task(service, doc.custom_google_task_id)
		frappe.db.set_value("ToDo", doc.name, "custom_google_task_id", None, update_modified=False)
		return "ToDo is Cancelled, Google Task deleted"
	task = service.tasks().get(tasklist="@default", task=doc.custom_google_task_id).execute()
	service.tasks().update(
		tasklist="@default", task=doc.custom_google_task_id, body=_task_body(doc, task)
	).execute()
	return "Google Task updated"


def _delete_task(service, task_id):
	if not task_id:
		return
	try:
		service.tasks().delete(tasklist="@default", task=task_id).execute()
	except Exception as e:
		if _http_status(e) not in (404, 410):  # already gone counts as deleted
			raise


def _task_body(doc, task: dict) -> dict:
	"""The same fields ToDo – Update Google Task and GSync – Create Google Task send."""
	from one_fm.overrides.todo import create_description_for_google_todo

	due = datetime.combine(getdate(doc.date or today()), datetime.min.time()).replace(
		hour=23, minute=59, second=59, tzinfo=timezone.utc
	)
	return {
		**task,
		"title": doc.custom_google_task_title or doc.name,
		"notes": create_description_for_google_todo(doc),
		"due": due.isoformat(),
		"status": "needsAction" if doc.status == "Open" else "completed",
	}
