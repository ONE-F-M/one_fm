"""
One-off cleanup: bring each user's Google Tasks in line with their ERP ToDos.

Google side: tasks in each user's default task list (deleted, completed, retitled).
ERP side: ToDo.custom_google_task_id cleared on Cancelled ToDos whose task is gone.
Run it after reclassify_rule_cancelled_todos, so the ToDo statuses are final first.

Why
	Cancelling a ToDo never removed its Google task, and failed Google calls were
	not retried, so users kept pending tasks for work that is finished or withdrawn
	(over 100 for some users). The old sync also prefixed some titles with
	"[Hey!! You cant do that, Close the task in ERPNext]".

For each user who has ToDos linked to Google, every task in their default list is
matched to a ToDo by custom_google_task_id:
	ToDo Cancelled                      -> delete the task, clear the link
	ToDo Closed, task still pending     -> mark the task completed
	ToDo Open                           -> leave it
	title carries the old warning       -> restore the title (with the action above)
	no ToDo has the id (orphan)         -> report only; deleted only with delete_orphans=True
Cancelled ToDos whose task no longer exists in the user's list get their link cleared.
A user whose list cannot be read completely is skipped, so nothing is cleared on a
partial listing.

Running it (needs the Google service account, so it only works once Google accepts
the site's key; on the production bench)
	Dry run (default, changes nothing on Google or in ERP, prints per-user counts):
		bench execute one_fm.scripts.cleanup_orphan_google_tasks.execute
	Apply:
		bench execute one_fm.scripts.cleanup_orphan_google_tasks.execute --kwargs "{'apply': True}"
	Some users only:
		bench execute one_fm.scripts.cleanup_orphan_google_tasks.execute --kwargs "{'users': ['abdullah@one-fm.com']}"

	ToDos are never saved (frappe.db.set_value, update_modified=False), so no hooks,
	Processa maps or sync jobs run. Commits after each user when applying. A second
	run finds nothing to change.
"""

import json
import re
from collections import Counter

import frappe
from frappe.utils import cint

WARNING_PREFIX = re.compile(r"^\s*\[Hey!! You cant do that, Close the task in ERPNext\]\s*-?\s*")
CHUNK = 500


def strip_warning(title):
	title = title or ""
	while WARNING_PREFIX.match(title):
		title = WARNING_PREFIX.sub("", title, count=1)
	return title


def has_warning(title):
	return bool(WARNING_PREFIX.match(title or ""))


def get_users():
	ToDo = frappe.qb.DocType("ToDo")
	rows = (
		frappe.qb.from_(ToDo)
		.select(ToDo.allocated_to)
		.distinct()
		.where(ToDo.custom_google_task_id.isnotnull())
		.where(ToDo.custom_google_task_id != "")
		.where(ToDo.allocated_to.isnotnull())
	).run(pluck=True)
	return sorted(rows)


def list_all_tasks(service):
	"""Every task in the default list, following pages. Raises if any page fails."""
	tasks, page_token = [], None
	while True:
		response = (
			service.tasks()
			.list(
				tasklist="@default",
				maxResults=100,
				showCompleted=True,
				showHidden=True,
				showDeleted=False,
				pageToken=page_token,
			)
			.execute()
		)
		tasks.extend(response.get("items") or [])
		page_token = response.get("nextPageToken")
		if not page_token:
			return tasks


STATUS_PRIORITY = {"Open": 0, "Closed": 1, "Cancelled": 2}


def get_todos_by_task_id(task_ids):
	"""
	ToDo per Google task id. Older duplicates can share one id; the most active
	ToDo wins (Open, then Closed, then Cancelled) so a task an Open ToDo still
	uses is never deleted because a Cancelled copy points at it too.
	"""
	todos = {}
	for i in range(0, len(task_ids), CHUNK):
		for todo in frappe.get_all(
			"ToDo",
			filters={"custom_google_task_id": ["in", task_ids[i : i + CHUNK]]},
			fields=["name", "status", "custom_google_task_id", "custom_google_task_title"],
		):
			current = todos.get(todo.custom_google_task_id)
			if not current or STATUS_PRIORITY.get(todo.status, 9) < STATUS_PRIORITY.get(current.status, 9):
				todos[todo.custom_google_task_id] = todo
	return todos


def get_linked_cancelled_todos(user):
	return frappe.get_all(
		"ToDo",
		filters={"allocated_to": user, "status": "Cancelled", "custom_google_task_id": ["is", "set"]},
		fields=["name", "custom_google_task_id"],
	)


def clear_link(todo_name):
	frappe.db.set_value("ToDo", todo_name, "custom_google_task_id", None, update_modified=False)


def plan_for_task(task, todo):
	"""
	What to do with one Google task: (action, new_title) where action is one of
	delete, complete, retitle, orphan, keep. new_title is set when the title needs restoring.
	"""
	new_title = None
	if has_warning(task.get("title")):
		erp_title = (todo or {}).get("custom_google_task_title") or ""
		new_title = strip_warning(erp_title) or strip_warning(task.get("title"))

	if not todo:
		return "orphan", None
	if todo.status == "Cancelled":
		return "delete", None
	if todo.status == "Closed" and task.get("status") != "completed":
		return "complete", new_title
	if new_title:
		return "retitle", new_title
	return "keep", None


def cleanup_user(user, service, apply, delete_orphans, counts, report):
	try:
		tasks = list_all_tasks(service)
	except Exception as e:
		counts["users skipped: task list unreadable"] += 1
		report["skipped"][user] = str(e)[:200]
		return

	todos = get_todos_by_task_id([t["id"] for t in tasks if t.get("id")])
	user_counts = Counter()
	gone_ids = set()

	for task in tasks:
		todo = todos.get(task.get("id"))
		action, new_title = plan_for_task(task, todo)
		if action == "orphan" and delete_orphans:
			action = "delete orphan"
		user_counts[action] += 1
		if action in ("keep", "orphan") or not apply:
			continue

		tasks_api = service.tasks()
		try:
			if action in ("delete", "delete orphan"):
				tasks_api.delete(tasklist="@default", task=task["id"]).execute()
				gone_ids.add(task["id"])
				if todo:
					clear_link(todo.name)
			else:
				body = {}
				if action == "complete":
					body["status"] = "completed"
				if new_title:
					body["title"] = new_title
				tasks_api.patch(tasklist="@default", task=task["id"], body=body).execute()
		except Exception as e:
			user_counts["failed: " + action] += 1
			report["errors"].append({"user": user, "task": task.get("id"), "action": action, "error": str(e)[:200]})

	# Cancelled ToDos still linked to a task that is no longer in the user's list.
	listed_ids = {t.get("id") for t in tasks} - gone_ids
	for todo in get_linked_cancelled_todos(user):
		if todo.custom_google_task_id not in listed_ids and todo.custom_google_task_id not in gone_ids:
			user_counts["link cleared: task already gone"] += 1
			if apply:
				clear_link(todo.name)

	if apply:
		frappe.db.commit()

	report["users"][user] = dict(user_counts)
	counts.update(user_counts)
	counts["users processed"] += 1


def execute(apply=False, users=None, delete_orphans=False):
	from one_fm.overrides.todo import get_google_task_service

	apply = bool(cint(apply))
	delete_orphans = bool(cint(delete_orphans))
	if isinstance(users, str):
		users = frappe.parse_json(users)
	users = users or get_users()

	counts = Counter()
	report = {"users": {}, "skipped": {}, "errors": []}
	for user in users:
		service = get_google_task_service(user)
		if not service:
			counts["users skipped: no Google service"] += 1
			report["skipped"][user] = "no Google service"
			continue
		cleanup_user(user, service, apply, delete_orphans, counts, report)

	summary = {"apply": apply, "delete_orphans": delete_orphans, "counts": dict(counts), **report}
	print(json.dumps(summary, indent=1, ensure_ascii=False))
	return summary
