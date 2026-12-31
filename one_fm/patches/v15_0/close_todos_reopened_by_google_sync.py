"""
Close again the ToDos the Google Task sync reopened after their users closed them.

Why
	When a user closed an ERP ToDo while a sync run was going, the run read the ToDo as it
	was when the run started (Open), took the completed Google Task for a tick in Google and
	answered it with the "[Hey!! You cant do that, Close the task in ERPNext]" title. That
	made the Google Task newer than the ToDo, so the next run set the Closed ToDo back to Open.
	The sync scripts are fixed; this patch puts back the status the users gave. It must run
	after the fixed scripts are live, or the sync would reopen these ToDos again.

Which ToDos
	ERP ToDos (with a reference, or a source other than Google Task) that are Open, linked to
	a Google Task, last changed by Administrator since SINCE, and whose last status change in
	their Version history is a close or cancel made before that last change. The sync reopened
	them with db_set, which writes no Version; a ToDo that a process reopened with a save has
	that change in its history and is left alone. Version stores translated status labels.

What changes
	ERP: one UPDATE per status puts back Closed or Cancelled; "modified" is not touched.
	Google: on production only, one queued job marks each Closed ToDo's task completed with
	the ToDo's own title, using the paced writes of clean_up_google_tasks_of_finished_todos.
	The live sync never sees these tasks again, as it only reads tasks changed in the last
	minutes. Results go to the Error Log as "Google Tasks: reopened ToDos completed again".

Safe to repeat: a second run finds nothing. For a list without changing anything:
	bench execute one_fm.patches.v15_0.close_todos_reopened_by_google_sync.dry_run
"""

import json
from collections import Counter, defaultdict

import frappe

# The rule that let a newer Google Task reopen a Closed ToDo went live on this day
SINCE = "2026-12-24 00:00:00"
CHUNK = 500
QUEUE = "default"
JOB_TIMEOUT = 1500
JOB_METHOD = "one_fm.patches.v15_0.close_todos_reopened_by_google_sync.complete_google_tasks"
CLOSED_LABELS = {"Closed", "مغلق"}
CANCELLED_LABELS = {"Cancelled", "Canceled", "ملغى", "ملغي", "ملغاة"}


def last_status_change(version_data):
	"""The status a Version set, or None when it did not change the status."""
	try:
		changed = json.loads(version_data or "{}").get("changed") or []
	except ValueError:
		return None
	new_status = None
	for row in changed:
		if row and row[0] == "status":
			new_status = row[2]
	return new_status


def status_to_restore(label):
	if label in CLOSED_LABELS:
		return "Closed"
	if label in CANCELLED_LABELS:
		return "Cancelled"
	return None


def find_reopened_todos():
	from one_fm.overrides.todo import is_erp_origin_todo

	candidates = [
		todo
		for todo in frappe.get_all(
			"ToDo",
			filters={
				"status": "Open",
				"custom_google_task_id": ["is", "set"],
				"modified_by": "Administrator",
				"modified": [">=", SINCE],
			},
			fields=[
				"name", "modified", "allocated_to", "reference_type", "custom_source",
				"custom_google_task_id", "custom_google_task_title",
			],
		)
		if is_erp_origin_todo(todo)
	]
	by_name = {todo.name: todo for todo in candidates}
	names = list(by_name)
	found = []
	for i in range(0, len(names), CHUNK):
		last = {}
		for version in frappe.get_all(
			"Version",
			filters={"ref_doctype": "ToDo", "docname": ["in", names[i : i + CHUNK]]},
			fields=["docname", "creation", "data"],
			order_by="creation asc",
		):
			new_status = last_status_change(version.data)
			if new_status:
				last[version.docname] = (version.creation, new_status)
		for name, (changed_on, new_status) in last.items():
			todo = by_name[name]
			restore = status_to_restore(new_status)
			if restore and changed_on < todo.modified:
				todo.restore_status = restore
				found.append(todo)
	return found


def restore_statuses(todos):
	ToDo = frappe.qb.DocType("ToDo")
	for status in ("Closed", "Cancelled"):
		names = [todo.name for todo in todos if todo.restore_status == status]
		for i in range(0, len(names), CHUNK):
			(
				frappe.qb.update(ToDo)
				.set(ToDo.status, status)
				.where(ToDo.name.isin(names[i : i + CHUNK]))
				.where(ToDo.status == "Open")
			).run()


def complete_google_tasks(todo_names):
	"""Queued job: mark the Google Task of each of these ToDos completed, with its own title."""
	from one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos import (
		apply_changes,
		get_service,
		strip_warning,
	)

	if isinstance(todo_names, str):
		todo_names = frappe.parse_json(todo_names)
	changes_by_user = defaultdict(list)
	for todo in frappe.get_all(
		"ToDo",
		filters={"name": ["in", todo_names], "status": "Closed", "custom_google_task_id": ["is", "set"]},
		fields=["name", "status", "allocated_to", "custom_google_task_id", "custom_google_task_title"],
	):
		changes_by_user[todo.allocated_to].append(
			{
				"task": todo.custom_google_task_id,
				"action": "complete",
				"title": strip_warning(todo.custom_google_task_title) or todo.name,
				"todo": todo.name,
				"status": todo.status,
			}
		)

	counts, errors = Counter(), []
	for user, changes in changes_by_user.items():
		service = get_service(user)
		if not service:
			counts["no Google service"] += len(changes)
			errors.append({"user": user, "tasks": [c["task"] for c in changes], "error": "no Google service"})
			continue
		user_counts, user_errors, stop, left = apply_changes(service, changes)
		counts.update(user_counts)
		errors.extend({"user": user, **error} for error in user_errors)
	frappe.log_error(
		title="Google Tasks: reopened ToDos completed again",
		message=frappe.as_json({"counts": dict(counts), "errors": errors[:50]}),
	)
	return counts


def queue_google_fix(todo_names):
	"""Queue the Google job, on production only: copies of the site share its users and key."""
	from one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos import (
		is_production,
		queue_is_reachable,
	)

	if not todo_names or not is_production():
		return False
	if not queue_is_reachable():
		frappe.log_error(
			title="Google Tasks: reopened ToDos not completed",
			message="The job queue (Redis) could not be reached. Run later:\n"
			+ "bench execute " + JOB_METHOD + " --kwargs \"{'todo_names': " + frappe.as_json(todo_names) + "}\"",
		)
		return False
	frappe.enqueue(JOB_METHOD, queue=QUEUE, timeout=JOB_TIMEOUT, enqueue_after_commit=True, todo_names=todo_names)
	return True


def execute():
	# Never fail migrate, and with it the deploy: whatever goes wrong is logged
	try:
		todos = find_reopened_todos()
		restore_statuses(todos)
		closed = [todo.name for todo in todos if todo.restore_status == "Closed"]
		queued = queue_google_fix(closed)
		print(f"ToDos reopened by the Google Task sync: {len(todos)} restored, Google job queued: {queued}")
	except Exception:
		frappe.log_error(
			title="Close ToDos reopened by the Google Task sync failed",
			message=frappe.get_traceback()[-1500:],
		)


def dry_run():
	todos = find_reopened_todos()
	for todo in todos:
		print(todo.name, todo.allocated_to, todo.reference_type, todo.modified, "->", todo.restore_status)
	print(len(todos), "ToDos would be restored")
	return [todo.name for todo in todos]
