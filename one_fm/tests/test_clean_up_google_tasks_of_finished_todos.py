import fnmatch
import importlib
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0 import clean_up_google_tasks_of_finished_todos as cleanup

USER = "google-cleanup@example.com"
OTHER = "other-cleanup@example.com"
WARNING = "[Hey!! You cant do that, Close the task in ERPNext] - "


class FakeResponse:
	def __init__(self, status):
		self.status = status


class FakeHttpError(Exception):
	def __init__(self, status, reason=""):
		super().__init__(f"<HttpError {status} {reason}>")
		self.resp = FakeResponse(status)


class FakeRequest:
	def __init__(self, fn):
		self.fn = fn

	def execute(self):
		return self.fn()


class FakeTasks:
	"""Stands in for service.tasks(): an in-memory default task list."""

	def __init__(self, tasks, page_size=2, fail_list=False, fail_writes=None):
		self.tasks = {t["id"]: dict(t) for t in tasks}
		self.page_size = page_size
		self.fail_list = fail_list
		# task id -> exception raised on every write, or a list of exceptions raised once each
		self.fail_writes = fail_writes or {}
		self.calls = []

	def list(self, tasklist, maxResults, showCompleted, showHidden, showDeleted, pageToken=None):
		def run():
			if self.fail_list:
				raise RuntimeError("Google refused")
			ids = sorted(self.tasks)
			start = int(pageToken or 0)
			page = {"items": [self.tasks[i] for i in ids[start : start + self.page_size]]}
			if start + self.page_size < len(ids):
				page["nextPageToken"] = str(start + self.page_size)
			return page

		return FakeRequest(run)

	def _write(self, task, fn):
		def run():
			failure = self.fail_writes.get(task)
			if isinstance(failure, list):
				if failure:
					raise failure.pop(0)
			elif failure:
				raise failure
			return fn()

		return FakeRequest(run)

	def delete(self, tasklist, task):
		def run():
			self.calls.append(("delete", task))
			self.tasks.pop(task)
			return ""

		return self._write(task, run)

	def patch(self, tasklist, task, body):
		def run():
			self.calls.append(("patch", task, body))
			self.tasks[task].update(body)
			return self.tasks[task]

		return self._write(task, run)


class FakeService:
	def __init__(self, tasks_api):
		self.tasks_api = tasks_api

	def tasks(self):
		return self.tasks_api


def make_todo(status, task_id, title="ERP title", user=USER):
	todo = frappe.get_doc(
		{
			"doctype": "ToDo",
			"name": "_t-gclean-" + frappe.generate_hash(length=8),
			"status": status,
			"allocated_to": user,
			"description": "Cleanup test",
			"custom_google_task_id": task_id,
			"custom_google_task_title": title,
		}
	)
	todo.db_insert()  # no hooks: no Processa map or Google call
	return todo


def task(task_id, status="needsAction", title="Google title"):
	return {"id": task_id, "status": status, "title": title}


class FakeQueue:
	"""frappe.enqueue stand-in: keeps jobs in order; drain() runs them like a worker would."""

	def __init__(self):
		self.jobs = []
		self.ran = []
		self.most_waiting = 0

	def enqueue(self, method, queue=None, timeout=None, enqueue_after_commit=None, **kwargs):
		self.jobs.append((method, queue, kwargs))
		self.most_waiting = max(self.most_waiting, len(self.jobs))

	def drain(self):
		while self.jobs:
			if len(self.ran) >= 200:
				raise AssertionError("the chain does not stop")
			method, queue, kwargs = self.jobs.pop(0)
			self.ran.append((method.rpartition(".")[2], queue, kwargs))
			module, _, function = method.rpartition(".")
			getattr(importlib.import_module(module), function)(**kwargs)


class TestCleanUpGoogleTasks(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		# Logs are recorded in memory: Error Log rows outlive the test rollback.
		self.logs = []
		self.queue = FakeQueue()
		self.allowance_patch = patch.object(cleanup, "use_daily_allowance", return_value=True)
		self.production_patch = patch.object(cleanup, "is_production", return_value=True)
		self.patches = [
			patch("frappe.db.commit"),
			patch.object(cleanup, "log_result", side_effect=self.record_result),
			patch("frappe.log_error", side_effect=self.record_error),
			patch.object(cleanup, "queue_is_reachable", return_value=True),
			patch.object(cleanup.time, "sleep"),
			patch("frappe.enqueue", side_effect=self.queue.enqueue),
			self.allowance_patch,
			self.production_patch,
		]
		for p in self.patches:
			p.start()
		self.sleep = cleanup.time.sleep
		self.clear_cache()

	def clear_cache(self):
		cleanup.state().delete(cleanup.running_key(), cleanup.plan_key(USER), cleanup.plan_key(OTHER))

	def record_result(self, user, stage, counts, errors=None):
		self.logs.append(
			{"title": "Google Tasks cleanup: " + user, "stage": stage, "counts": dict(counts), "errors": errors or []}
		)

	def waits(self):
		"""The retry waits, without the pause after each write."""
		return [c.args[0] for c in self.sleep.call_args_list if c.args[0] != cleanup.WRITE_PAUSE_SECONDS]

	def record_error(self, title=None, message=None, **kwargs):
		self.logs.append({"title": title, "message": message})

	def logs_titled(self, title):
		return [log for log in self.logs if log["title"] == title]

	def batch_counts(self, user=USER):
		return [
			log["counts"]
			for log in self.logs_titled("Google Tasks cleanup: " + user)
			if log["stage"] == "batch done"
		]

	def chain_messages(self):
		return [log["message"] for log in self.logs_titled("Google Tasks cleanup")]

	def tearDown(self):
		self.clear_cache()
		for p in self.patches:
			p.stop()
		frappe.db.rollback()

	def run_cleanup(self, tasks_api, users=(USER,)):
		"""tasks_api: one FakeTasks for USER, or {user: FakeTasks}; each user has their own list."""
		apis = tasks_api if isinstance(tasks_api, dict) else {USER: tasks_api}

		def service(user):
			return FakeService(apis[user]) if apis.get(user) is not None else None

		with (
			patch.object(cleanup, "get_service", side_effect=service),
			patch.object(cleanup, "google_accepts_key", return_value=True),
		):
			queued = cleanup.enqueue_cleanup(users=list(users))
			self.queue.drain()
		return queued

	def link_of(self, todo):
		return frappe.db.get_value("ToDo", todo.name, "custom_google_task_id")

	def test_each_task_gets_the_action_for_its_todo(self):
		cancelled = make_todo("Cancelled", "t-cancelled")
		closed = make_todo("Closed", "t-closed")
		closed_done = make_todo("Closed", "t-closed-done")
		open_todo = make_todo("Open", "t-open")
		api = FakeTasks(
			[
				task("t-cancelled"),
				task("t-closed"),
				task("t-closed-done", status="completed"),
				task("t-open"),
				task("t-orphan"),
			]
		)

		self.run_cleanup(api)

		self.assertNotIn("t-cancelled", api.tasks)
		self.assertIsNone(self.link_of(cancelled))
		self.assertEqual(api.tasks["t-closed"]["status"], "completed")
		self.assertEqual(self.link_of(closed), "t-closed")
		self.assertEqual(api.tasks["t-open"]["status"], "needsAction")
		self.assertIn("t-orphan", api.tasks)
		self.assertEqual(self.link_of(closed_done), "t-closed-done")
		self.assertEqual(self.link_of(open_todo), "t-open")
		self.assertEqual(len(api.calls), 2)
		self.assertEqual(self.chain_messages(), ["Started for 1 users.", "Finished: 1 users done."])
		self.assertFalse(cleanup.is_running())

	def test_warning_title_is_restored(self):
		make_todo("Closed", "t-warn-closed", title="Approve leave LA-1")
		make_todo("Open", "t-warn-open", title=WARNING + WARNING + "Check timesheet")
		api = FakeTasks(
			[
				task("t-warn-closed", title=WARNING + "Approve leave LA-1"),
				task("t-warn-open", title=WARNING + WARNING + "Check timesheet"),
			]
		)

		self.run_cleanup(api)

		self.assertEqual(
			api.tasks["t-warn-closed"],
			{"id": "t-warn-closed", "status": "completed", "title": "Approve leave LA-1"},
		)
		self.assertEqual(api.tasks["t-warn-open"]["title"], "Check timesheet")
		self.assertEqual(api.tasks["t-warn-open"]["status"], "needsAction")

	def test_open_todo_with_completed_task_keeps_its_title(self):
		# The live sync re-adds the warning to a completed task whose ToDo is Open,
		# so restoring the title there would be undone within minutes.
		make_todo("Open", "t-open-done", title="Check timesheet")
		api = FakeTasks([task("t-open-done", status="completed", title=WARNING + "Check timesheet")])

		self.run_cleanup(api)

		self.assertEqual(api.calls, [])

	def test_link_cleared_when_task_already_gone(self):
		gone = make_todo("Cancelled", "t-gone")

		self.run_cleanup(FakeTasks([]))

		self.assertIsNone(self.link_of(gone))

	def test_shared_task_id_is_not_deleted_while_an_open_todo_uses_it(self):
		make_todo("Cancelled", "t-shared")
		open_todo = make_todo("Open", "t-shared")
		api = FakeTasks([task("t-shared")])

		self.run_cleanup(api)

		self.assertIn("t-shared", api.tasks)
		self.assertEqual(self.link_of(open_todo), "t-shared")

	def test_unreadable_list_skips_the_user_and_changes_nothing(self):
		cancelled = make_todo("Cancelled", "t-cancelled")
		gone = make_todo("Cancelled", "t-gone")
		api = FakeTasks([task("t-cancelled")], fail_list=True)

		self.run_cleanup(api)

		self.assertEqual(self.link_of(cancelled), "t-cancelled")
		self.assertEqual(self.link_of(gone), "t-gone")
		self.assertEqual(
			[log["stage"] for log in self.logs_titled("Google Tasks cleanup: " + USER)],
			["skipped: task list unreadable"],
		)

	def test_failed_delete_keeps_the_link_for_a_rerun(self):
		failed = make_todo("Cancelled", "t-1")
		deleted = make_todo("Cancelled", "t-2")
		api = FakeTasks([task("t-1"), task("t-2")], fail_writes={"t-1": FakeHttpError(500, "backendError")})

		self.run_cleanup(api)

		self.assertEqual(self.link_of(failed), "t-1")
		self.assertIsNone(self.link_of(deleted))
		self.assertEqual(self.batch_counts()[0], {"failed: delete": 1, "delete done": 1})

	def test_task_deleted_meanwhile_still_clears_the_link(self):
		cancelled = make_todo("Cancelled", "t-1")
		api = FakeTasks([task("t-1")], fail_writes={"t-1": FakeHttpError(404, "notFound")})

		self.run_cleanup(api)

		self.assertIsNone(self.link_of(cancelled))

	def test_chain_never_holds_more_than_one_job(self):
		for i in range(5):
			make_todo("Cancelled", f"t-{i}")
			make_todo("Cancelled", f"o-{i}", user=OTHER)
		api = FakeTasks([task(f"t-{i}") for i in range(5)])
		other = FakeTasks([task(f"o-{i}") for i in range(5)])

		with patch.object(cleanup, "BATCH_SIZE", 2):
			self.run_cleanup({USER: api, OTHER: other}, users=(USER, OTHER))

		self.assertEqual(self.queue.most_waiting, 1)
		self.assertEqual({queue for _, queue, _ in self.queue.ran}, {"default"})
		steps = [(kw.get("index", 0), kw.get("planned", False)) for _, _, kw in self.queue.ran]
		# USER: plan, 3 batches of 2/2/1, end of plan; OTHER the same; then the finish step.
		self.assertEqual(
			steps, [(0, False)] + [(0, True)] * 4 + [(1, False)] + [(1, True)] * 4 + [(2, False)]
		)
		self.assertEqual(api.tasks, {})
		self.assertEqual(other.tasks, {})
		self.assertEqual([sum(c.values()) for c in self.batch_counts()], [2, 2, 1])

	def test_daily_limit_pauses_the_chain_and_keeps_what_is_left(self):
		first = make_todo("Cancelled", "t-1")
		make_todo("Cancelled", "t-2")
		make_todo("Cancelled", "t-3")
		make_todo("Cancelled", "o-1", user=OTHER)
		api = FakeTasks(
			[task("t-1"), task("t-2"), task("t-3")],
			fail_writes={"t-2": FakeHttpError(403, "dailyLimitExceeded")},
		)
		other = FakeTasks([task("o-1")])

		self.run_cleanup({USER: api, OTHER: other}, users=(USER, OTHER))

		self.assertEqual(sorted(api.tasks), ["t-2", "t-3"])
		self.assertEqual(sorted(other.tasks), ["o-1"])
		self.assertIsNone(self.link_of(first))
		self.assertEqual(self.waits(), [])
		self.assertEqual(
			self.batch_counts()[0], {"delete done": 1, "left for a rerun: Google daily limit": 2}
		)
		# What is left stays in Redis for a while, then expires on its own.
		self.assertGreater(cleanup.state().ttl(cleanup.plan_key(USER)), 0)
		self.assertEqual([c["task"] for c in cleanup.next_batch(USER)], ["t-2", "t-3"])
		self.assertIn("Paused at " + USER, self.chain_messages()[-1])
		self.assertIn("2 of 2 users not finished", self.chain_messages()[-1])
		self.assertIn(cleanup.RERUN_HINT, self.chain_messages()[-1])
		self.assertFalse(cleanup.is_running())

	def test_plan_is_kept_in_batches_that_expire(self):
		changes = [
			{"task": f"t-{i}", "action": "delete", "title": None, "todo": "x", "status": "Cancelled"}
			for i in range(5)
		]
		with patch.object(cleanup, "BATCH_SIZE", 2):
			cleanup.save_plan(USER, changes)

		self.assertGreater(cleanup.state().ttl(cleanup.plan_key(USER)), cleanup.DAY_SECONDS)
		self.assertEqual([len(cleanup.next_batch(USER)) for _ in range(3)], [2, 2, 1])
		self.assertIsNone(cleanup.next_batch(USER))

	def test_rerun_after_a_pause_finishes_the_work(self):
		make_todo("Cancelled", "t-1")
		make_todo("Cancelled", "t-2")
		api = FakeTasks(
			[task("t-1"), task("t-2")], fail_writes={"t-2": [FakeHttpError(403, "dailyLimitExceeded")]}
		)
		self.run_cleanup(api)
		self.assertEqual(sorted(api.tasks), ["t-2"])

		self.run_cleanup(api)

		self.assertEqual(api.tasks, {})
		self.assertEqual(self.chain_messages()[-1], "Finished: 1 users done.")

	def test_per_minute_rate_limit_waits_and_retries(self):
		make_todo("Cancelled", "t-1")
		make_todo("Cancelled", "t-2")
		api = FakeTasks(
			[task("t-1"), task("t-2")],
			fail_writes={
				"t-1": [FakeHttpError(403, "userRateLimitExceeded"), FakeHttpError(429, "rateLimitExceeded")]
			},
		)

		self.run_cleanup(api)

		self.assertEqual(api.tasks, {})
		self.assertEqual(self.waits(), [5, 15])
		self.assertEqual(self.batch_counts()[0], {"delete done": 2})

	def test_batch_waits_no_longer_than_its_budget(self):
		for i in range(3):
			make_todo("Cancelled", f"t-{i}")
		limited = FakeHttpError(429, "rateLimitExceeded")
		api = FakeTasks(
			[task(f"t-{i}") for i in range(3)],
			fail_writes={"t-0": [limited, limited, limited], "t-1": [limited, limited, limited]},
		)

		self.run_cleanup(api)

		# t-0 waits 5+15+45 = 65 s and succeeds; t-1 may wait 5+15 more, then 45 would pass 120.
		self.assertEqual(self.waits()[:5], [5, 15, 45, 5, 15])
		self.assertEqual(self.batch_counts()[0], {"delete done": 1, "left for a rerun: Google rate limit": 2})
		# The rest goes back to the end of the queue and is made by the next step.
		self.assertEqual(api.tasks, {})

	def test_rate_limit_that_does_not_clear_pauses_the_chain(self):
		make_todo("Cancelled", "t-1")
		make_todo("Cancelled", "t-2")
		api = FakeTasks(
			[task("t-1"), task("t-2")], fail_writes={"t-1": FakeHttpError(429, "rateLimitExceeded")}
		)

		self.run_cleanup(api)

		self.assertEqual(sorted(api.tasks), ["t-1", "t-2"])
		self.assertEqual(len(self.batch_counts()), cleanup.MAX_RATE_LIMITED_STEPS)
		self.assertEqual(self.batch_counts()[-1], {"left for a rerun: Google rate limit": 2})
		self.assertIn("Paused at", self.chain_messages()[-1])
		self.assertEqual(len(cleanup.next_batch(USER)), 2)

	def test_quota_exceeded_waits_like_a_rate_limit(self):
		# What Google Tasks answered on production after 140 writes in under a minute.
		quota = FakeHttpError(
			403,
			'returned "Quota Exceeded". Details: "[{\'message\': \'Quota Exceeded\', '
			"'domain': 'usageLimits', 'reason': 'quotaExceeded'}]\"",
		)
		make_todo("Cancelled", "t-1")
		make_todo("Cancelled", "t-2")
		api = FakeTasks([task("t-1"), task("t-2")], fail_writes={"t-1": [quota]})

		self.run_cleanup(api)

		self.assertEqual(api.tasks, {})
		self.assertEqual(self.waits(), [5])
		self.assertEqual(self.batch_counts()[0], {"delete done": 2})
		self.assertEqual(self.chain_messages()[-1], "Finished: 1 users done.")

	def test_quota_exceeded_that_does_not_clear_pauses_without_calling_it_daily(self):
		make_todo("Cancelled", "t-1")
		api = FakeTasks([task("t-1")], fail_writes={"t-1": FakeHttpError(403, "quotaExceeded")})

		self.run_cleanup(api)

		self.assertEqual(sorted(api.tasks), ["t-1"])
		self.assertEqual(self.batch_counts()[-1], {"left for a rerun: Google rate limit": 1})
		self.assertNotIn("Google daily limit", self.chain_messages()[-1])

	def test_each_write_is_paced(self):
		for i in range(3):
			make_todo("Cancelled", f"t-{i}")
		api = FakeTasks([task(f"t-{i}") for i in range(3)])

		self.run_cleanup(api)

		pauses = [c for c in self.sleep.call_args_list if c.args[0] == cleanup.WRITE_PAUSE_SECONDS]
		self.assertEqual(len(pauses), 3)

	def test_a_stop_logs_googles_answer(self):
		make_todo("Cancelled", "t-1")
		api = FakeTasks([task("t-1")], fail_writes={"t-1": FakeHttpError(403, "dailyLimitExceeded")})

		self.run_cleanup(api)

		errors = [log for log in self.logs_titled("Google Tasks cleanup: " + USER) if log.get("errors")]
		self.assertEqual(len(errors), 1)
		self.assertIn("dailyLimitExceeded", errors[0]["errors"][0]["error"])
		self.assertEqual(errors[0]["errors"][0]["stopped"], cleanup.STOP_DAILY_LIMIT)

	def test_cleanup_daily_limit_stops_before_writing(self):
		make_todo("Cancelled", "t-1")
		make_todo("Cancelled", "t-2")
		api = FakeTasks([task("t-1"), task("t-2")])

		with patch.object(cleanup, "use_daily_allowance", side_effect=[True, False]):
			self.run_cleanup(api)

		self.assertEqual(sorted(api.tasks), ["t-2"])
		self.assertEqual(
			self.batch_counts()[0], {"delete done": 1, "left for a rerun: cleanup daily limit": 1}
		)
		self.assertIn("cleanup daily limit", self.chain_messages()[-1])

	def test_daily_allowance_counts_per_google_quota_day(self):
		self.allowance_patch.stop()  # the real counter, in the queue Redis
		redis, key = cleanup.state(), cleanup.state_key("writes:2026-12-24")
		redis.delete(key)
		try:
			with (
				patch.object(cleanup, "DAILY_WRITE_LIMIT", 2),
				patch.object(cleanup, "google_quota_day", return_value="2026-12-24"),
			):
				self.assertEqual([cleanup.use_daily_allowance() for _ in range(3)], [True, True, False])
			self.assertGreater(redis.ttl(key), cleanup.DAY_SECONDS)
		finally:
			redis.delete(key)
			self.allowance_patch.start()

	def test_state_survives_a_deploy_clearing_the_cache(self):
		# Deploys run bench migrate, build and clear-cache, which empty the cache
		# Redis; the plan, the daily count and the running marker must outlive that.
		# Rather than flush the whole cache Redis (every site on a shared bench),
		# clear this site's keys as migrate does and drop any cleanup key the cache
		# Redis holds, as bench build would.
		self.allowance_patch.stop()
		redis, counter = cleanup.state(), cleanup.state_key("writes:2026-12-24")
		redis.delete(counter)
		try:
			with patch.object(cleanup, "google_quota_day", return_value="2026-12-24"):
				cleanup.save_plan(
					USER,
					[{"task": "t-1", "action": "delete", "title": None, "todo": "x", "status": "Cancelled"}],
				)
				cleanup.mark_running()
				cleanup.use_daily_allowance()

				frappe.clear_cache()
				for key in frappe.cache.scan_iter("*google_tasks_cleanup*"):
					frappe.cache.delete(key)

				self.assertTrue(cleanup.is_running())
				self.assertEqual(int(redis.get(counter)), 1)
				self.assertEqual([c["task"] for c in cleanup.next_batch(USER)], ["t-1"])
		finally:
			redis.delete(counter)
			self.allowance_patch.start()

	def test_state_is_kept_per_site(self):
		for key in (cleanup.plan_key(USER), cleanup.running_key(), cleanup.state_key("writes:2026-12-24")):
			self.assertIn(":" + frappe.local.site + ":", key)

	def test_state_keys_are_allowed_for_the_rq_redis_user(self):
		# With use_rq_auth on, the bench's Redis user may only use keys matching
		# Frappe's own ACL rules; anything else fails with "No permissions".
		from frappe.utils.redis_queue import RedisQueue

		rules = [rule.replace("[^", "[!") for rule in RedisQueue.get_acl_key_rules()]  # Redis glob to fnmatch
		for key in (cleanup.plan_key(USER), cleanup.running_key(), cleanup.state_key("writes:2026-12-24")):
			self.assertTrue(any(fnmatch.fnmatchcase(key, rule) for rule in rules), key)

	def test_patch_never_fails_migrate(self):
		with patch.object(cleanup, "state", side_effect=RuntimeError("No permissions to access a key")):
			cleanup.execute()

		(log,) = self.logs_titled("Google Tasks cleanup not started")
		self.assertIn("No permissions to access a key", log["message"])
		self.assertEqual(self.queue.jobs, [])

	def test_quota_day_follows_pacific_time(self):
		# 10:30 in Kuwait on the 25th is still the 24th in California.
		utc = frappe.utils.get_datetime("2026-12-25 07:30:00")
		with patch(
			"frappe.utils.get_datetime_in_timezone",
			side_effect=lambda tz: frappe.utils.convert_utc_to_timezone(utc, tz),
		):
			self.assertEqual(cleanup.google_quota_day(), "2026-12-24")

	def test_user_without_google_service_is_passed_over(self):
		make_todo("Cancelled", "o-1", user=OTHER)
		api = FakeTasks([task("o-1")])

		with (
			patch.object(cleanup, "google_accepts_key", return_value=True),
			patch.object(
				cleanup, "get_service", side_effect=lambda user: None if user == USER else FakeService(api)
			),
		):
			cleanup.enqueue_cleanup(users=[USER, OTHER])
			self.queue.drain()

		self.assertEqual(api.tasks, {})
		self.assertEqual(
			[log["stage"] for log in self.logs_titled("Google Tasks cleanup: " + USER)],
			["skipped: no Google service"],
		)

	def test_service_lost_mid_plan_drops_the_rest_of_that_user(self):
		for i in range(4):
			make_todo("Cancelled", f"t-{i}")
		make_todo("Cancelled", "o-1", user=OTHER)
		api = FakeTasks([task(f"t-{i}") for i in range(4)])
		other = FakeTasks([task("o-1")])
		calls = {"n": 0}

		def service(user):
			if user == OTHER:
				return FakeService(other)
			calls["n"] += 1
			# USER: planning and the first batch get a service, the second batch does not.
			return None if calls["n"] == 3 else FakeService(api)

		with (
			patch.object(cleanup, "BATCH_SIZE", 2),
			patch.object(cleanup, "google_accepts_key", return_value=True),
			patch.object(cleanup, "get_service", side_effect=service),
		):
			cleanup.enqueue_cleanup(users=[USER, OTHER])
			self.queue.drain()

		self.assertEqual(sorted(api.tasks), ["t-2", "t-3"])
		self.assertEqual(other.tasks, {})
		self.assertIsNone(cleanup.next_batch(USER))
		self.assertEqual(self.chain_messages()[-1], "Finished: 2 users done.")

	def test_failing_step_does_not_end_the_chain(self):
		make_todo("Cancelled", "o-1", user=OTHER)
		other = FakeTasks([task("o-1")])
		real_save = cleanup.save_plan

		def save(user, changes):
			if user == USER:
				raise RuntimeError("redis went away")
			return real_save(user, changes)

		with patch.object(cleanup, "save_plan", side_effect=save), patch("frappe.db.rollback"):
			self.run_cleanup({USER: FakeTasks([]), OTHER: other}, users=(USER, OTHER))

		self.assertEqual(other.tasks, {})
		self.assertIn(
			"skipped: step failed",
			[log["stage"] for log in self.logs_titled("Google Tasks cleanup: " + USER)],
		)
		self.assertEqual(self.chain_messages()[-1], "Finished: 2 users done.")

	def test_chain_says_so_when_the_next_step_cannot_be_queued(self):
		make_todo("Cancelled", "t-1")
		api = FakeTasks([task("t-1")])

		with patch.object(cleanup, "queue_step", side_effect=ConnectionError("redis went away")):
			self.run_cleanup(api, users=(USER, OTHER))

		self.assertEqual(self.queue.jobs, [])
		self.assertIn("Stopped at " + USER, self.chain_messages()[-1])
		self.assertIn("2 of 2 users not finished", self.chain_messages()[-1])
		self.assertIn(cleanup.RERUN_HINT, self.chain_messages()[-1])
		self.assertFalse(cleanup.is_running())

	def test_patch_runs_only_for_the_named_users(self):
		with patch.object(cleanup, "google_accepts_key", return_value=True):
			cleanup.execute()

		(job,) = self.queue.jobs
		self.assertEqual(job[2]["users"], ["abdullah@one-fm.com"])
		self.assertEqual(cleanup.PATCH_USERS, ["abdullah@one-fm.com"])

	def test_no_users_means_nothing_not_everyone(self):
		with patch.object(cleanup, "google_accepts_key", return_value=True):
			self.assertEqual(cleanup.enqueue_cleanup([]), 0)
			self.assertEqual(cleanup.enqueue_cleanup(None), 0)

		self.assertEqual(self.queue.jobs, [])
		self.assertFalse(cleanup.is_running())

	def test_nothing_queued_while_google_refuses_the_key(self):
		cancelled = make_todo("Cancelled", "t-cancelled")

		with (
			patch.object(cleanup, "get_service", return_value=None),
			patch.object(frappe.cache, "get_value", return_value=None),
		):
			queued = cleanup.enqueue_cleanup(users=[USER])

		self.assertEqual(queued, 0)
		self.assertEqual(self.queue.jobs, [])
		self.assertEqual(self.link_of(cancelled), "t-cancelled")
		self.assertEqual(len(self.logs_titled("Google Tasks cleanup not started")), 1)

	def test_nothing_queued_outside_production(self):
		cancelled = make_todo("Cancelled", "t-cancelled")
		api = FakeTasks([task("t-cancelled")])

		with (
			patch.object(cleanup, "is_production", return_value=False),
			patch.object(cleanup, "google_accepts_key") as accepts,
		):
			queued = self.run_cleanup(api)

		self.assertEqual(queued, 0)
		self.assertEqual(self.queue.ran, [])
		self.assertIn("t-cancelled", api.tasks)
		self.assertEqual(self.link_of(cancelled), "t-cancelled")
		accepts.assert_not_called()
		(log,) = self.logs_titled("Google Tasks cleanup not started")
		self.assertIn("not production", log["message"])

	def test_is_production_follows_the_onefm_setting(self):
		self.production_patch.stop()  # the real check
		try:
			for value, expected in ((0, False), (None, False), (1, True)):
				with patch("one_fm.utils.production_domain", return_value=value):
					self.assertIs(cleanup.is_production(), expected)
			with patch.object(frappe.db, "get_single_value", return_value=0) as setting:
				self.assertFalse(cleanup.is_production())
			setting.assert_called_with("ONEFM General Setting", "is_production")
		finally:
			self.production_patch.start()

	def test_nothing_queued_while_the_job_queue_is_unreachable(self):
		with (
			patch.object(cleanup, "queue_is_reachable", return_value=False),
			patch.object(cleanup, "google_accepts_key") as accepts,
		):
			queued = cleanup.enqueue_cleanup(users=[USER])

		self.assertEqual(queued, 0)
		self.assertEqual(self.queue.jobs, [])
		accepts.assert_not_called()
		(log,) = self.logs_titled("Google Tasks cleanup not started")
		self.assertIn("Redis", log["message"])
		self.assertIn(cleanup.RERUN_HINT, log["message"])
		self.assertIn("'users'", cleanup.RERUN_HINT)

	def test_second_chain_is_not_started_while_one_runs(self):
		with patch.object(cleanup, "google_accepts_key", return_value=True):
			self.assertEqual(cleanup.enqueue_cleanup(users=[USER]), 1)
			self.assertEqual(cleanup.enqueue_cleanup(users=[USER]), 0)

		self.assertEqual(len(self.queue.jobs), 1)
		(log,) = self.logs_titled("Google Tasks cleanup not started")
		self.assertIn("already running", log["message"])

	def test_key_accepted_without_a_call_once_the_live_sync_got_a_token(self):
		with (
			patch.object(cleanup, "get_service") as get_service,
			patch.object(frappe.cache, "get_value", return_value=1),
		):
			self.assertTrue(cleanup.google_accepts_key([USER]))
		get_service.assert_not_called()

	def test_key_check_tries_only_a_few_recent_users(self):
		users = [f"key-check-{i}@example.com" for i in range(6)]
		for i, user in enumerate(users):
			todo = make_todo("Open", f"k-{i}", user=user)
			frappe.db.set_value(
				"ToDo", todo.name, "modified", f"2026-01-0{i + 1} 10:00:00", update_modified=False
			)
		tried = []

		def refuse(user):
			tried.append(user)

		with (
			patch.object(cleanup, "get_service", side_effect=refuse),
			patch.object(frappe.cache, "get_value", return_value=None),
		):
			self.assertFalse(cleanup.google_accepts_key(users))

		self.assertEqual(tried, [users[5], users[4], users[3]])

	def test_service_without_a_token_does_not_prove_the_key(self):
		# get_google_task_service returns a service when Google is unreachable;
		# only its success marker for the day proves the key is accepted.
		api = FakeService(FakeTasks([]))
		with (
			patch.object(cleanup, "get_service", return_value=api),
			patch.object(cleanup, "most_recent_users", side_effect=lambda users: users),
		):
			with patch.object(frappe.cache, "get_value", return_value=None):
				self.assertFalse(cleanup.google_accepts_key([USER]))
			with patch.object(frappe.cache, "get_value", side_effect=[None, 1]):
				self.assertTrue(cleanup.google_accepts_key([USER]))

	def test_todo_changed_after_planning_is_left_alone(self):
		reopened = make_todo("Cancelled", "t-reopened")
		relinked = make_todo("Cancelled", "t-relinked")
		closed = make_todo("Cancelled", "t-still-cancelled")
		api = FakeTasks([task("t-reopened"), task("t-relinked"), task("t-still-cancelled")])
		service = FakeService(api)
		_, changes, _ = cleanup.plan_user(USER, service)

		frappe.db.set_value("ToDo", reopened.name, "status", "Open", update_modified=False)
		frappe.db.set_value("ToDo", relinked.name, "custom_google_task_id", "t-new", update_modified=False)
		with patch.object(cleanup, "get_service", return_value=service):
			cleanup.apply_batch(USER, changes)

		self.assertIn("t-reopened", api.tasks)
		self.assertEqual(self.link_of(reopened), "t-reopened")
		self.assertIn("t-relinked", api.tasks)
		self.assertEqual(self.link_of(relinked), "t-new")
		self.assertNotIn("t-still-cancelled", api.tasks)
		self.assertIsNone(self.link_of(closed))
		self.assertEqual(
			self.batch_counts()[-1],
			{"delete done": 1, "skipped: ToDo changed since planning": 2},
		)

	def test_dry_run_changes_nothing(self):
		cancelled = make_todo("Cancelled", "t-cancelled")
		make_todo("Closed", "t-closed")
		make_todo("Cancelled", "t-gone")
		api = FakeTasks([task("t-cancelled"), task("t-closed")])

		with patch.object(cleanup, "get_service", return_value=FakeService(api)):
			result = cleanup.dry_run(USER)

		self.assertEqual(api.calls, [])
		self.assertEqual(self.link_of(cancelled), "t-cancelled")
		self.assertEqual(result["changes"], 2)
		self.assertEqual(result["links to clear"], 1)
		self.assertIsNone(cleanup.next_batch(USER))
		self.assertEqual(self.queue.jobs, [])

	def test_second_run_changes_nothing(self):
		make_todo("Cancelled", "t-cancelled")
		make_todo("Closed", "t-closed")
		make_todo("Cancelled", "t-gone")
		api = FakeTasks([task("t-cancelled"), task("t-closed")])
		self.run_cleanup(api)
		api.calls.clear()

		self.run_cleanup(api)

		self.assertEqual(api.calls, [])
