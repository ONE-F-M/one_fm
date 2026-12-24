"""
Bring each user's Google Tasks in line with their ERP ToDos.

Google side: tasks in each user's default task list (deleted, completed, retitled).
ERP side: ToDo.custom_google_task_id cleared when its task is deleted or already gone.
Runs after reclassify_finished_todo_statuses, so ToDo statuses are final first.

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
	title carries the old warning       -> restore the title (with the action above),
	                                       unless the ToDo is Open and the task completed:
	                                       the live sync would put the warning straight back
	no ToDo has the id (orphan)         -> report only, never deleted
Cancelled ToDos whose task is no longer in the user's list get their link cleared.
A user whose list cannot be read completely is skipped, so nothing is cleared on a
partial listing.

How it runs
	The patch itself only checks that the job queue is reachable and that Google
	accepts the site's key, then queues one planning job per user; migrate is not
	held up. Jobs use the default queue, not long: the site has a single long
	worker that roster and attendance jobs depend on. Each planning job reads the
	user's list once, clears links to tasks already gone, and queues the Google
	changes in batches of BATCH_SIZE, each well inside the default job timeout.

	Google's quota is shared with the live ToDo sync, so the cleanup makes at most
	DAILY_WRITE_LIMIT writes a day. On a per minute rate limit a batch waits and
	retries; on the daily limit (Google's or ours) it stops and logs how many
	changes are left, and a rerun the next day picks them up.
	Results go to the Error Log as "Google Tasks cleanup: <user>".

	If the queue is unreachable or Google does not accept the key, nothing is
	queued and one Error Log "Google Tasks cleanup not started" says why. To run
	it again later, change the comment on this patch's line in patches.txt (Patch
	Log is keyed on the line) or run enqueue_cleanup with bench execute.

	Everything is safe to repeat: a second run finds nothing to change.
	For a dry run of one user:
		bench execute one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos.dry_run --kwargs "{'user': 'someone@one-fm.com'}"
"""

import re
import time
from collections import Counter

import frappe

WARNING_PREFIX = re.compile(r"^\s*\[Hey!! You cant do that, Close the task in ERPNext\]\s*-?\s*")
CHUNK = 500
QUEUE = "default"
# A batch is about 100 writes of 0.2 to 0.5 s plus any rate limit waits: inside 300 s.
BATCH_SIZE = 100
BATCH_TIMEOUT = 300
# Listing a large user (about 300 pages of 100 tasks) and matching their ToDos.
PLAN_TIMEOUT = 900
STATUS_PRIORITY = {"Open": 0, "Closed": 1, "Cancelled": 2}
# Google writes per day for the cleanup; the rest of the project quota stays with the live sync.
DAILY_WRITE_LIMIT = 15000
DAY_SECONDS = 24 * 60 * 60
DAILY_LIMIT_MARKERS = ("dailyLimitExceeded", "quotaExceeded", "per day")
RATE_LIMIT_MARKERS = ("rateLimitExceeded", "userRateLimitExceeded")
# Waits before retrying a change Google refused with a per minute rate limit,
# and the most a batch may wait in total so it stays inside its timeout.
RETRY_WAITS = (5, 15, 45)
MAX_WAIT_PER_BATCH = 120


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


def get_service(user):
	from one_fm.overrides.todo import get_google_task_service

	return get_google_task_service(user)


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


def clear_link(todo_name):
	frappe.db.set_value("ToDo", todo_name, "custom_google_task_id", None, update_modified=False)


def plan_for_task(task, todo):
	"""
	What to do with one Google task: (action, new_title). action is one of
	delete, complete, retitle, orphan, keep; new_title is set when the title needs restoring.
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
	if new_title and not (todo.status == "Open" and task.get("status") == "completed"):
		return "retitle", new_title
	return "keep", None


def plan_user(user, service):
	"""
	Read the user's list and decide every change. Returns (counts, changes, gone)
	where changes are the Google writes and gone the Cancelled ToDos whose task is
	no longer listed. Raises if the list cannot be read in full.
	"""
	tasks = list_all_tasks(service)
	todos = get_todos_by_task_id([t["id"] for t in tasks if t.get("id")])
	counts, changes = Counter(), []
	for task in tasks:
		todo = todos.get(task.get("id"))
		action, new_title = plan_for_task(task, todo)
		counts[action] += 1
		if action in ("delete", "complete", "retitle"):
			changes.append(
				{
					"task": task["id"],
					"action": action,
					"title": new_title,
					"todo": todo.name,
					"status": todo.status,
				}
			)

	listed = {t.get("id") for t in tasks}
	gone = [
		todo.name
		for todo in frappe.get_all(
			"ToDo",
			filters={"allocated_to": user, "status": "Cancelled", "custom_google_task_id": ["is", "set"]},
			fields=["name", "custom_google_task_id"],
		)
		if todo.custom_google_task_id not in listed
	]
	if gone:
		counts["link cleared: task already gone"] += len(gone)
	return counts, changes, gone


def http_status(error):
	return getattr(getattr(error, "resp", None), "status", None)


def is_daily_limit(error):
	return http_status(error) in (403, 429) and any(marker in str(error) for marker in DAILY_LIMIT_MARKERS)


def is_rate_limit(error):
	"""A per minute limit: worth waiting for. Checked after is_daily_limit."""
	status = http_status(error)
	return status == 429 or (status == 403 and any(marker in str(error) for marker in RATE_LIMIT_MARKERS))


def is_not_found(error):
	return http_status(error) in (404, 410)


def use_daily_allowance():
	"""Count one Google write for today; False once today's DAILY_WRITE_LIMIT is spent."""
	key = frappe.cache.make_key("google_tasks_cleanup_writes:" + frappe.utils.today())
	used = frappe.cache.incr(key)
	if used == 1:
		frappe.cache.expire(key, 2 * DAY_SECONDS)
	return used <= DAILY_WRITE_LIMIT


def write_change(service, change):
	if change["action"] == "delete":
		service.tasks().delete(tasklist="@default", task=change["task"]).execute()
		return
	body = {"title": change["title"]} if change["title"] else {}
	if change["action"] == "complete":
		body["status"] = "completed"
	service.tasks().patch(tasklist="@default", task=change["task"], body=body).execute()


def apply_changes(service, changes):
	"""
	Make the Google writes. Waits and retries on a per minute rate limit; stops at
	the daily limit, Google's or DAILY_WRITE_LIMIT. Returns (counts, errors).
	"""
	counts, errors = Counter(), []
	waited = 0
	for done, change in enumerate(changes):
		stop = None
		if not use_daily_allowance():
			stop = "left for a rerun: cleanup daily limit"
		waits = list(RETRY_WAITS)
		while not stop:
			try:
				write_change(service, change)
				counts[change["action"] + " done"] += 1
				outcome = "done"
			except Exception as e:
				if is_daily_limit(e):
					stop = "left for a rerun: Google daily limit"
					break
				if is_rate_limit(e):
					if waits and waited + waits[0] <= MAX_WAIT_PER_BATCH:
						wait = waits.pop(0)
						waited += wait
						time.sleep(wait)
						continue
					stop = "left for a rerun: Google rate limit"
					break
				if is_not_found(e):
					counts[change["action"] + ": task already gone"] += 1
					outcome = "gone"
				else:
					counts["failed: " + change["action"]] += 1
					errors.append({"task": change["task"], "action": change["action"], "error": str(e)[:200]})
					outcome = "failed"
			break
		if stop:
			counts[stop] += len(changes) - done
			break
		if outcome != "failed" and change["action"] == "delete":
			clear_link(change["todo"])
	return counts, errors


def log_result(user, stage, counts, errors=None):
	frappe.log_error(
		title=f"Google Tasks cleanup: {user}"[:140],
		message=frappe.as_json({"stage": stage, "counts": dict(counts), "errors": (errors or [])[:50]}),
	)


def plan_user_job(user):
	service = get_service(user)
	if not service:
		log_result(user, "skipped: no Google service", {})
		return
	try:
		counts, changes, gone = plan_user(user, service)
	except Exception as e:
		log_result(user, "skipped: task list unreadable", {}, [{"error": str(e)[:200]}])
		return

	for todo_name in gone:
		clear_link(todo_name)
	frappe.db.commit()

	for i in range(0, len(changes), BATCH_SIZE):
		frappe.enqueue(
			"one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos.apply_batch_job",
			queue=QUEUE,
			timeout=BATCH_TIMEOUT,
			user=user,
			changes=changes[i : i + BATCH_SIZE],
		)
	log_result(user, f"planned, {len(changes)} Google changes queued", counts)


def still_planned(changes):
	"""
	Drop changes whose ToDo moved on since planning (reopened, closed or relinked),
	since the batch can run a while after the user's list was read.
	"""
	current = {
		todo.name: todo
		for todo in frappe.get_all(
			"ToDo",
			filters={"name": ["in", [c["todo"] for c in changes]]},
			fields=["name", "status", "custom_google_task_id"],
		)
	}
	keep = []
	for change in changes:
		todo = current.get(change["todo"])
		if todo and todo.status == change["status"] and todo.custom_google_task_id == change["task"]:
			keep.append(change)
	return keep


def apply_batch_job(user, changes):
	service = get_service(user)
	if not service:
		log_result(user, "batch skipped: no Google service", {"left for a rerun": len(changes)})
		return
	valid = still_planned(changes)
	counts, errors = apply_changes(service, valid)
	if len(valid) < len(changes):
		counts["skipped: ToDo changed since planning"] += len(changes) - len(valid)
	frappe.db.commit()
	log_result(user, "batch done", counts, errors)


def google_accepts_key(users):
	"""
	True once Google has issued a token for one of these users today.
	get_google_task_service still returns a service when Google is unreachable, so
	a service alone does not prove the key works; its success marker for the day does.
	"""
	from one_fm.overrides.todo import _google_cache_key

	marker = _google_cache_key("ok", frappe.utils.today())
	for user in users:
		if get_service(user) and frappe.cache.get_value(marker, expires=True):
			return True
	return False


def queue_is_reachable():
	"""
	frappe.enqueue runs a job on the spot when Redis is unreachable during migrate,
	which would run the whole cleanup inside migrate; check first.
	"""
	from frappe.utils.background_jobs import get_redis_conn

	try:
		return bool(get_redis_conn().ping())
	except Exception:
		return False


def not_started(reason):
	frappe.log_error(
		title="Google Tasks cleanup not started",
		message=(
			reason + " Nothing was queued. Once that is fixed, change the comment on "
			"clean_up_google_tasks_of_finished_todos in patches.txt or run enqueue_cleanup with bench execute."
		),
	)
	return 0


def enqueue_cleanup(users=None):
	"""Queue a planning job per user, if the queue is up and Google accepts the key. Returns how many were queued."""
	if isinstance(users, str):
		users = frappe.parse_json(users)
	users = users or get_users()
	if not users:
		return 0

	if not queue_is_reachable():
		return not_started("The background job queue (Redis) could not be reached.")
	if not google_accepts_key(users):
		return not_started(
			"Google did not issue a token for any user with linked ToDos: the key was refused "
			'or Google could not be reached. The Error Log entries starting "Google Tasks:" show which.'
		)

	for user in users:
		frappe.enqueue(
			"one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos.plan_user_job",
			queue=QUEUE,
			timeout=PLAN_TIMEOUT,
			enqueue_after_commit=True,
			user=user,
		)
	return len(users)


def execute():
	queued = enqueue_cleanup()
	print(f"Google Tasks cleanup: {queued} users queued")


def dry_run(user):
	"""Counts for one user without changing anything on Google or in ERP."""
	service = get_service(user)
	if not service:
		print("No Google service for", user)
		return None
	counts, changes, gone = plan_user(user, service)
	result = {"user": user, "counts": dict(counts), "changes": len(changes), "links to clear": len(gone)}
	print(frappe.as_json(result))
	return result
