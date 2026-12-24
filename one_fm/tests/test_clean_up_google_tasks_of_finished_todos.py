import importlib
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0 import clean_up_google_tasks_of_finished_todos as cleanup

USER = "google-cleanup@example.com"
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


def run_now(method, queue=None, timeout=None, enqueue_after_commit=None, **kwargs):
	"""frappe.enqueue stand-in that runs the job straight away."""
	module, _, function = method.rpartition(".")
	return getattr(importlib.import_module(module), function)(**kwargs)


class TestCleanUpGoogleTasks(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		# Logs are recorded in memory: Error Log rows outlive the test rollback.
		self.logs = []
		self.patches = [
			patch("frappe.db.commit"),
			patch.object(cleanup, "log_result", side_effect=self.record_result),
			patch("frappe.log_error", side_effect=self.record_error),
			patch.object(cleanup, "queue_is_reachable", return_value=True),
		]
		self.allowance_patch = patch.object(cleanup, "use_daily_allowance", return_value=True)
		self.patches.append(self.allowance_patch)
		self.sleep_patch = patch.object(cleanup.time, "sleep")
		self.patches.append(self.sleep_patch)
		for p in self.patches:
			p.start()
		self.sleep = cleanup.time.sleep

	def record_result(self, user, stage, counts, errors=None):
		self.logs.append({"title": "Google Tasks cleanup: " + user, "stage": stage, "counts": dict(counts)})

	def record_error(self, title=None, message=None, **kwargs):
		self.logs.append({"title": title, "message": message})

	def logs_titled(self, title):
		return [log for log in self.logs if log["title"] == title]

	def tearDown(self):
		for p in self.patches:
			p.stop()
		frappe.db.rollback()

	def run_cleanup(self, tasks_api, users=(USER,)):
		service = FakeService(tasks_api) if tasks_api is not None else None
		with (
			patch.object(cleanup, "get_service", return_value=service),
			patch.object(cleanup, "google_accepts_key", return_value=True),
			patch("frappe.enqueue", side_effect=run_now),
		):
			return cleanup.enqueue_cleanup(users=list(users))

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

	def batch_counts(self):
		return [
			log["counts"]
			for log in self.logs_titled("Google Tasks cleanup: " + USER)
			if log["stage"] == "batch done"
		]

	def test_daily_limit_stops_the_batch_and_counts_what_is_left(self):
		first = make_todo("Cancelled", "t-1")
		make_todo("Cancelled", "t-2")
		make_todo("Cancelled", "t-3")
		api = FakeTasks(
			[task("t-1"), task("t-2"), task("t-3")],
			fail_writes={"t-2": FakeHttpError(403, "dailyLimitExceeded")},
		)

		self.run_cleanup(api)

		self.assertEqual(sorted(api.tasks), ["t-2", "t-3"])
		self.assertIsNone(self.link_of(first))
		self.sleep.assert_not_called()
		self.assertEqual(
			self.batch_counts()[0], {"delete done": 1, "left for a rerun: Google daily limit": 2}
		)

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
		self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [5, 15])
		self.assertEqual(self.batch_counts()[0], {"delete done": 2})

	def test_rate_limit_that_does_not_clear_stops_the_batch(self):
		make_todo("Cancelled", "t-1")
		make_todo("Cancelled", "t-2")
		api = FakeTasks(
			[task("t-1"), task("t-2")], fail_writes={"t-1": FakeHttpError(429, "rateLimitExceeded")}
		)

		self.run_cleanup(api)

		self.assertEqual(sorted(api.tasks), ["t-1", "t-2"])
		self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [5, 15, 45])
		self.assertEqual(self.batch_counts()[0], {"left for a rerun: Google rate limit": 2})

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
		self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [5, 15, 45, 5, 15])
		self.assertEqual(sorted(api.tasks), ["t-1", "t-2"])
		self.assertEqual(self.batch_counts()[0], {"delete done": 1, "left for a rerun: Google rate limit": 2})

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

	def test_daily_allowance_counts_per_day(self):
		self.allowance_patch.stop()  # the real counter, in the cache Redis
		key = frappe.cache.make_key("google_tasks_cleanup_writes:" + frappe.utils.today())
		frappe.cache.delete(key)
		try:
			with patch.object(cleanup, "DAILY_WRITE_LIMIT", 2):
				self.assertEqual([cleanup.use_daily_allowance() for _ in range(3)], [True, True, False])
			self.assertGreater(frappe.cache.ttl(key), cleanup.DAY_SECONDS)
		finally:
			frappe.cache.delete(key)
			self.allowance_patch.start()

	def test_task_deleted_meanwhile_still_clears_the_link(self):
		cancelled = make_todo("Cancelled", "t-1")
		api = FakeTasks([task("t-1")], fail_writes={"t-1": FakeHttpError(404, "notFound")})

		self.run_cleanup(api)

		self.assertIsNone(self.link_of(cancelled))

	def test_failed_delete_keeps_the_link_for_a_rerun(self):
		failed = make_todo("Cancelled", "t-1")
		deleted = make_todo("Cancelled", "t-2")
		api = FakeTasks([task("t-1"), task("t-2")], fail_writes={"t-1": FakeHttpError(500, "backendError")})

		self.run_cleanup(api)

		self.assertEqual(self.link_of(failed), "t-1")
		self.assertIsNone(self.link_of(deleted))
		self.assertEqual(self.batch_counts()[0], {"failed: delete": 1, "delete done": 1})

	def test_nothing_queued_while_google_refuses_the_key(self):
		cancelled = make_todo("Cancelled", "t-cancelled")

		with patch.object(cleanup, "get_service", return_value=None), patch("frappe.enqueue") as enqueue:
			queued = cleanup.enqueue_cleanup(users=[USER])

		self.assertEqual(queued, 0)
		enqueue.assert_not_called()
		self.assertEqual(self.link_of(cancelled), "t-cancelled")
		self.assertEqual(len(self.logs_titled("Google Tasks cleanup not started")), 1)

	def test_nothing_queued_while_the_job_queue_is_unreachable(self):
		with (
			patch.object(cleanup, "queue_is_reachable", return_value=False),
			patch.object(cleanup, "google_accepts_key") as accepts,
			patch("frappe.enqueue") as enqueue,
		):
			queued = cleanup.enqueue_cleanup(users=[USER])

		self.assertEqual(queued, 0)
		enqueue.assert_not_called()
		accepts.assert_not_called()
		(log,) = self.logs_titled("Google Tasks cleanup not started")
		self.assertIn("Redis", log["message"])

	def test_open_todo_with_completed_task_keeps_its_title(self):
		# The live sync re-adds the warning to a completed task whose ToDo is Open,
		# so restoring the title there would be undone within minutes.
		make_todo("Open", "t-open-done", title="Check timesheet")
		api = FakeTasks([task("t-open-done", status="completed", title=WARNING + "Check timesheet")])

		self.run_cleanup(api)

		self.assertEqual(api.calls, [])

	def test_service_without_a_token_does_not_prove_the_key(self):
		# get_google_task_service returns a service when Google is unreachable;
		# only its success marker for the day proves the key is accepted.
		api = FakeService(FakeTasks([]))
		with patch.object(cleanup, "get_service", return_value=api):
			with patch.object(frappe.cache, "get_value", return_value=None):
				self.assertFalse(cleanup.google_accepts_key([USER]))
			with patch.object(frappe.cache, "get_value", return_value=1):
				self.assertTrue(cleanup.google_accepts_key([USER]))
		with (
			patch.object(cleanup, "get_service", return_value=None),
			patch.object(frappe.cache, "get_value", return_value=1),
		):
			self.assertFalse(cleanup.google_accepts_key([USER]))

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
			cleanup.apply_batch_job(USER, changes)

		self.assertIn("t-reopened", api.tasks)
		self.assertEqual(self.link_of(reopened), "t-reopened")
		self.assertIn("t-relinked", api.tasks)
		self.assertEqual(self.link_of(relinked), "t-new")
		self.assertNotIn("t-still-cancelled", api.tasks)
		self.assertIsNone(self.link_of(closed))
		self.assertEqual(
			self.logs_titled("Google Tasks cleanup: " + USER)[-1]["counts"],
			{"delete done": 1, "skipped: ToDo changed since planning": 2},
		)

	def test_patch_only_queues_one_planning_job_per_user(self):
		api = FakeTasks([])
		with (
			patch.object(cleanup, "get_service", return_value=FakeService(api)),
			patch.object(cleanup, "google_accepts_key", return_value=True),
			patch("frappe.enqueue") as enqueue,
		):
			queued = cleanup.enqueue_cleanup(users=[USER, "other-cleanup@example.com"])

		self.assertEqual(queued, 2)
		self.assertEqual(
			[c.kwargs["user"] for c in enqueue.call_args_list], [USER, "other-cleanup@example.com"]
		)
		self.assertTrue(all(c.args[0].endswith(".plan_user_job") for c in enqueue.call_args_list))
		# Not the long queue: the site has one long worker that roster and attendance need.
		self.assertEqual({c.kwargs["queue"] for c in enqueue.call_args_list}, {"default"})
		self.assertEqual(api.calls, [])

	def test_google_changes_are_queued_in_batches(self):
		for i in range(5):
			make_todo("Cancelled", f"t-{i}")
		api = FakeTasks([task(f"t-{i}") for i in range(5)])
		jobs = []

		def capture(method, **kwargs):
			jobs.append((method.rpartition(".")[2], len(kwargs.get("changes") or [])))
			self.assertEqual(kwargs["queue"], "default")
			return run_now(method, **kwargs)

		with (
			patch.object(cleanup, "BATCH_SIZE", 2),
			patch.object(cleanup, "get_service", return_value=FakeService(api)),
			patch.object(cleanup, "google_accepts_key", return_value=True),
			patch("frappe.enqueue", side_effect=capture),
		):
			cleanup.enqueue_cleanup(users=[USER])

		self.assertEqual(
			jobs,
			[("plan_user_job", 0), ("apply_batch_job", 2), ("apply_batch_job", 2), ("apply_batch_job", 1)],
		)
		self.assertEqual(api.tasks, {})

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

	def test_second_run_changes_nothing(self):
		make_todo("Cancelled", "t-cancelled")
		make_todo("Closed", "t-closed")
		make_todo("Cancelled", "t-gone")
		api = FakeTasks([task("t-cancelled"), task("t-closed")])
		self.run_cleanup(api)
		api.calls.clear()

		self.run_cleanup(api)

		self.assertEqual(api.calls, [])
