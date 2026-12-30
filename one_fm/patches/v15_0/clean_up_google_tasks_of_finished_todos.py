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

Only for the users in PATCH_USERS, who asked for it through a helpdesk ticket,
so the rest of the Google quota stays with the live sync. For each of them,
every task in their default list is matched to a ToDo by custom_google_task_id:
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
	The patch itself only decides whether to start, then queues the first step of
	a chain; migrate is not held up. It starts only when all of these hold, and
	otherwise queues nothing and logs one Error Log "Google Tasks cleanup not
	started" saying why:
		- the site is production (ONEFM General Setting > Is Production): staging,
		  BA and local copies carry the same users and Google key but older ToDos,
		  so acting there would change real users' tasks from stale data;
		- the job queue (Redis) is reachable, or frappe.enqueue would run the whole
		  cleanup inside migrate;
		- no cleanup is already running;
		- Google has issued a token today (the live sync's marker, or at most
		  KEY_CHECK_USERS users tried, since each try can wait for Google's timeout).
	Any other error while starting is logged the same way, so the patch can never
	fail migrate or the deploy.

	The site has two default workers and one long worker, which roster,
	attendance, the live Google sync and imports all depend on, so the cleanup
	never has more than one job queued. Each step either plans one user (reads
	their list once, clears links to tasks already gone, keeps the changes in
	batches of BATCH_SIZE) or makes one batch of Google writes, then queues the
	next step at the back of the default queue.

	Plans, the daily count and the running marker live in the job queue's Redis,
	not the cache Redis, which every deploy empties (bench migrate, build and
	clear-cache). Their keys start with "rq:" because, with use_rq_auth on, the
	Redis user every site's jobs use may only touch keys matching Frappe's ACL
	rules.

	Google's quota is shared with the live ToDo sync, so the cleanup makes at most
	DAILY_WRITE_LIMIT writes per Google quota day (Pacific time); listing tasks is
	not counted, one read per 100 tasks. On a per minute rate
	limit a batch waits and retries. On the daily limit (Google's or ours), or a
	rate limit that does not clear, the chain pauses and logs what is left; a
	rerun the next day plans again and picks it up.

	Results go to the Error Log as "Google Tasks cleanup: <user>", and the chain's
	start, pause, stop and finish as "Google Tasks cleanup". A "Started" with no
	"Finished", "Paused" or "Stopped" within a day means a worker was killed mid
	step: run it again. RERUN_HINT says how; enqueue_cleanup needs the users named.

	Everything is safe to repeat: a second run finds nothing to change.
	For a dry run of one user:
		bench execute one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos.dry_run --kwargs "{'user': 'someone@one-fm.com'}"
"""

import json
import re
import time
from collections import Counter

import frappe
from frappe.query_builder.functions import Max

WARNING_PREFIX = re.compile(r"^\s*\[Hey!! You cant do that, Close the task in ERPNext\]\s*-?\s*")
CHUNK = 500
QUEUE = "default"
STEP_METHOD = "one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos.run_step"
# A batch is about 100 writes of 0.2 to 0.5 s, the pause after each and any rate limit waits.
BATCH_SIZE = 100
# Pause after each Google write. Google refused one user's writes with quotaExceeded
# at about 170 a minute; one a second keeps the cleanup well below that.
WRITE_PAUSE_SECONDS = 1
# Planning a large user lists about 300 pages of 100 tasks and matches their ToDos.
STEP_TIMEOUT = 900
STATUS_PRIORITY = {"Open": 0, "Closed": 1, "Cancelled": 2}
# Google writes per quota day for the cleanup; the rest of the project quota stays with the live sync.
DAILY_WRITE_LIMIT = 15000
GOOGLE_QUOTA_TIMEZONE = "America/Los_Angeles"
DAY_SECONDS = 24 * 60 * 60
# Each step refreshes the running marker; it lapses on its own if the chain dies.
RUNNING_SECONDS = 60 * 60
PLAN_SECONDS = 3 * DAY_SECONDS
# How often a batch whose rate limit does not clear goes back to the end of the
# queue before the chain pauses.
MAX_RATE_LIMITED_STEPS = 3
# Users tried when no token has been issued today; each try can wait for Google's timeout.
KEY_CHECK_USERS = 3
# How to start it again, in every log that ends or skips a run. Patch Log is keyed
# on the patches.txt line, so changing its comment runs the patch again.
RERUN_HINT = (
	"To run it again, change the comment on clean_up_google_tasks_of_finished_todos in patches.txt, or run: "
	"bench execute one_fm.patches.v15_0.clean_up_google_tasks_of_finished_todos.enqueue_cleanup "
	"--kwargs \"{'users': ['user@one-fm.com']}\""
)
STOP_OWN_LIMIT = "left for a rerun: cleanup daily limit"
STOP_DAILY_LIMIT = "left for a rerun: Google daily limit"
STOP_RATE_LIMIT = "left for a rerun: Google rate limit"
STOP_NO_SERVICE = "no Google service"
DAILY_LIMIT_MARKERS = ("dailyLimitExceeded", "per day")
# Google Tasks answers a user's short term limit with quotaExceeded, so it is
# waited for like a rate limit; only the markers above stop for the day.
RATE_LIMIT_MARKERS = ("rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded")
# Waits before retrying a change Google refused with a short term limit,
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
	"""A short term limit: worth waiting for. Checked after is_daily_limit."""
	status = http_status(error)
	return status == 429 or (status == 403 and any(marker in str(error) for marker in RATE_LIMIT_MARKERS))


def is_not_found(error):
	return http_status(error) in (404, 410)


def google_quota_day():
	"""Google's daily quota resets at midnight Pacific time, not at midnight here."""
	return frappe.utils.get_datetime_in_timezone(GOOGLE_QUOTA_TIMEZONE).date().isoformat()


def use_daily_allowance():
	"""Count one Google write for the quota day; False once DAILY_WRITE_LIMIT is spent."""
	redis, key = state(), state_key("writes:" + google_quota_day())
	used = redis.incr(key)
	if used == 1:
		redis.expire(key, 2 * DAY_SECONDS)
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
	Make the Google writes, pausing WRITE_PAUSE_SECONDS after each. Waits and
	retries on a short term limit; stops at the daily limit, Google's or
	DAILY_WRITE_LIMIT, or a limit that does not clear. Returns (counts, errors,
	stop, left): stop is the reason it stopped early, with Google's answer in
	errors, and left the changes it did not make.
	"""
	counts, errors = Counter(), []
	waited = 0
	for done, change in enumerate(changes):
		stop = None
		if not use_daily_allowance():
			stop = STOP_OWN_LIMIT
		waits = list(RETRY_WAITS)
		while not stop:
			try:
				write_change(service, change)
				counts[change["action"] + " done"] += 1
				outcome = "done"
				time.sleep(WRITE_PAUSE_SECONDS)
			except Exception as e:
				if is_daily_limit(e):
					stop = STOP_DAILY_LIMIT
				elif is_rate_limit(e):
					if waits and waited + waits[0] <= MAX_WAIT_PER_BATCH:
						wait = waits.pop(0)
						waited += wait
						time.sleep(wait)
						continue
					stop = STOP_RATE_LIMIT
				if stop:
					errors.append({"task": change["task"], "action": change["action"], "error": str(e)[:300], "stopped": stop})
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
			return counts, errors, stop, changes[done:]
		if outcome != "failed" and change["action"] == "delete":
			clear_link(change["todo"])
	return counts, errors, None, []


def log_result(user, stage, counts, errors=None):
	frappe.log_error(
		title=f"Google Tasks cleanup: {user}"[:140],
		message=frappe.as_json({"stage": stage, "counts": dict(counts), "errors": (errors or [])[:50]}),
	)


def state():
	"""
	Where the cleanup keeps its plans, daily count and running marker: the job
	queue's Redis. Every deploy empties the cache Redis (bench migrate and
	clear-cache delete the site's keys, bench build flushes it), which would lose
	them mid cleanup; the queue's Redis holds the chain's own jobs and is left alone.
	"""
	from frappe.utils.background_jobs import get_redis_conn

	return get_redis_conn()


def state_key(name):
	"""
	Under "rq:": with use_rq_auth on, the Redis user every site's jobs use may only
	touch keys matching Frappe's ACL rules (rq:[^q]*, rq:queues, rq:queue:<bench>:*).
	"""
	return f"rq:one_fm:google_tasks_cleanup:{frappe.local.site}:{name}"


def plan_key(user):
	return state_key("plan:" + user)


def running_key():
	return state_key("running")


def save_plan(user, changes):
	"""Keep the user's changes in Redis, one list entry per batch, so job payloads stay small."""
	redis, key = state(), plan_key(user)
	redis.delete(key)
	for i in range(0, len(changes), BATCH_SIZE):
		redis.rpush(key, frappe.as_json(changes[i : i + BATCH_SIZE]))
	if changes:
		redis.expire(key, PLAN_SECONDS)


def next_batch(user):
	raw = state().lpop(plan_key(user))
	return json.loads(raw) if raw else None


def put_back(user, changes):
	"""
	Return unmade changes to the front of the plan. Taking its last batch removed
	the list, so set the expiry again.
	"""
	redis, key = state(), plan_key(user)
	redis.lpush(key, frappe.as_json(changes))
	redis.expire(key, PLAN_SECONDS)


def plan_user_step(user):
	"""Plan one user: clear links to tasks already gone and keep the Google changes. Returns how many."""
	service = get_service(user)
	if not service:
		log_result(user, "skipped: no Google service", {})
		return 0
	try:
		counts, changes, gone = plan_user(user, service)
	except Exception as e:
		log_result(user, "skipped: task list unreadable", {}, [{"error": str(e)[:200]}])
		return 0

	for todo_name in gone:
		clear_link(todo_name)
	frappe.db.commit()
	save_plan(user, changes)
	log_result(user, f"planned, {len(changes)} Google changes", counts)
	return len(changes)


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


def apply_batch(user, changes):
	"""Make one batch of Google writes. Returns (stop, left) as apply_changes does."""
	service = get_service(user)
	if not service:
		return STOP_NO_SERVICE, []
	valid = still_planned(changes)
	counts, errors, stop, left = apply_changes(service, valid)
	if len(valid) < len(changes):
		counts["skipped: ToDo changed since planning"] += len(changes) - len(valid)
	frappe.db.commit()
	log_result(user, "batch done", counts, errors)
	return stop, left


def mark_running():
	state().set(running_key(), 1, ex=RUNNING_SECONDS)


def is_running():
	return bool(state().exists(running_key()))


def clear_running():
	state().delete(running_key())


def log_chain(message):
	frappe.log_error(title="Google Tasks cleanup", message=message)


def queue_step(**kwargs):
	frappe.enqueue(STEP_METHOD, queue=QUEUE, timeout=STEP_TIMEOUT, **kwargs)


def run_step(users, index=0, planned=False, rate_limited=0):
	"""
	One step of the chain: plan users[index], or make its next batch of Google
	writes. Queues the next step at the back of the queue, so the cleanup never
	holds more than one job and other jobs run in between.
	"""
	if index >= len(users):
		clear_running()
		log_chain(f"Finished: {len(users)} users done.")
		return
	mark_running()
	user = users[index]
	try:
		next_step = take_step(users, index, planned, rate_limited)
	except Exception:
		# One user's problem must not end the chain for everyone after them.
		frappe.db.rollback()
		log_result(user, "skipped: step failed", {}, [{"error": frappe.get_traceback()[-1000:]}])
		state().delete(plan_key(user))
		next_step = {"index": index + 1}
	if not next_step:
		return
	try:
		queue_step(users=users, **next_step)
	except Exception:
		# Without the next step the chain ends here; say so instead of stopping silently.
		clear_running()
		log_chain(
			f"Stopped at {user}: the next step could not be queued. "
			f"{len(users) - index} of {len(users)} users not finished. {RERUN_HINT}\n"
			+ frappe.get_traceback()[-1000:]
		)


def take_step(users, index, planned, rate_limited):
	"""Do one step for users[index]. Returns the next step's arguments, or None to pause."""
	user = users[index]
	if not planned:
		if plan_user_step(user):
			return {"index": index, "planned": True}
		return {"index": index + 1}

	changes = next_batch(user)
	if changes is None:
		return {"index": index + 1}

	stop, left = apply_batch(user, changes)
	if stop == STOP_NO_SERVICE:
		log_result(
			user,
			"rest of the plan dropped: no Google service",
			{"batches": 1 + state().llen(plan_key(user))},
		)
		state().delete(plan_key(user))
		return {"index": index + 1}
	if left:
		put_back(user, left)
	if not stop:
		return {"index": index, "planned": True}
	if stop == STOP_RATE_LIMIT and rate_limited + 1 < MAX_RATE_LIMITED_STEPS:
		return {"index": index, "planned": True, "rate_limited": rate_limited + 1}

	clear_running()
	log_chain(
		f"Paused at {user} ({stop}). {len(users) - index} of {len(users)} users not finished. "
		f"Wait until Google's quota resets (midnight Pacific time). {RERUN_HINT}"
	)
	return None


def google_accepts_key(users):
	"""
	True once Google has issued a token today. The live sync sets the day's marker
	whenever a token is issued, so it usually answers with no call at all.
	get_google_task_service still returns a service when Google is unreachable, so
	a service alone does not prove the key works; only the marker does. At most
	KEY_CHECK_USERS users are tried, the ones with the most recent ToDos first,
	since each try can wait for Google's timeout.
	"""
	from one_fm.overrides.todo import _google_cache_key

	marker = _google_cache_key("ok", frappe.utils.today())
	if frappe.cache.get_value(marker, expires=True):
		return True
	for user in most_recent_users(users)[:KEY_CHECK_USERS]:
		if get_service(user) and frappe.cache.get_value(marker, expires=True):
			return True
	return False


def most_recent_users(users):
	"""Users ordered by their latest ToDo, newest first: the likeliest to still have a Google account."""
	ToDo = frappe.qb.DocType("ToDo")
	latest = (
		frappe.qb.from_(ToDo)
		.select(ToDo.allocated_to, Max(ToDo.modified).as_("latest"))
		.where(ToDo.allocated_to.isin(users))
		.groupby(ToDo.allocated_to)
		.orderby(Max(ToDo.modified), order=frappe.qb.desc)
	).run(pluck=True)
	return latest + [user for user in users if user not in latest]


def is_production():
	"""
	Staging, BA and local copies carry production's users and Google key but older
	ToDos; acting on them would change real users' tasks from stale data.
	"""
	from one_fm.utils import production_domain

	return bool(production_domain())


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
		message=(reason + " Nothing was queued. Once that is fixed: " + RERUN_HINT),
	)
	return 0


def enqueue_cleanup(users):
	"""
	Start the chain for these users, if this is production, the queue is up,
	Google accepts the key and no chain is running. Returns how many users it
	will go through. There is no "everyone": each user is named on purpose.
	"""
	if isinstance(users, str):
		users = frappe.parse_json(users)
	if not users:
		return 0

	if not is_production():
		return not_started(
			"This site is not production (ONEFM General Setting > Is Production is off), and its ToDos "
			"are a copy of production's: changing Google Tasks from here would act on real users."
		)
	if not queue_is_reachable():
		return not_started("The background job queue (Redis) could not be reached.")
	if is_running():
		return not_started(
			"A cleanup is already running; its steps refresh the marker " + running_key() + "."
		)
	if not google_accepts_key(users):
		return not_started(
			"Google did not issue a token for any user with linked ToDos: the key was refused "
			'or Google could not be reached. The Error Log entries starting "Google Tasks:" show which.'
		)

	mark_running()
	log_chain(f"Started for {len(users)} users.")
	frappe.enqueue(STEP_METHOD, queue=QUEUE, timeout=STEP_TIMEOUT, enqueue_after_commit=True, users=users)
	return len(users)


# Users who asked for their old Google Tasks to be cleaned up (HD 1831834 for the
# first). For another ticket, add the user here and change this patch's comment
# in patches.txt so it runs again; a user already cleaned up only has their list
# read again, nothing changes for them.
PATCH_USERS = ["abdullah@one-fm.com"]


def execute():
	# The patch must never fail migrate, and with it the deploy: whatever goes
	# wrong is logged and the cleanup can be started again later.
	try:
		queued = enqueue_cleanup(PATCH_USERS)
	except Exception:
		queued = not_started("Starting failed:\n" + frappe.get_traceback()[-1500:])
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
