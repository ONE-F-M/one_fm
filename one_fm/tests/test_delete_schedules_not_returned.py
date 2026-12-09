# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-002018: clearing the roster of an employee who did not come back from leave."""

import unittest
from unittest.mock import patch

import frappe
from frappe.query_builder import Table
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, now_datetime, today

import one_fm.overrides.employee as employee_module
from one_fm.overrides.employee import (
	NOT_RETURNED_FROM_LEAVE,
	POST_SCHEDULER_CHECKER_PROCESS_ID,
	clear_roster_for_non_return,
	clear_roster_for_non_returned_employees,
	clear_schedules_for_non_return,
	delete_employee_schedules_from,
	latest_resumption_date,
)


def _an_operations_shift():
	shift = frappe.db.get_value(
		"Operations Shift",
		{"status": "Active", "shift_type": ["is", "set"]},
		["name", "site", "project", "shift_type"],
		order_by="creation asc",
		as_dict=True,
	)
	if not shift:
		raise unittest.SkipTest("No active Operations Shift on this site to test against")
	return shift


def _raw_insert(doctype, **fields):
	"""Insert one row with no controller hooks and no link validation (test fixtures only)."""
	doc = frappe.new_doc(doctype)
	doc.update(fields)
	if not doc.get("name"):
		doc.name = frappe.generate_hash(length=12)
	doc.set_user_and_timestamp()
	# Only columns the table really has: a site can carry a Custom Field in the metadata
	# whose column is missing, and a plain db_insert would then fail on it.
	columns = set(frappe.db.get_table_columns(doctype))
	values = {k: v for k, v in doc.get_valid_dict(convert_dates_to_str=True).items() if k in columns}
	table = Table(f"tab{doctype}")
	frappe.qb.into(table).columns(*values.keys()).insert(*values.values()).run()
	return doc


def _an_active_employee():
	name = frappe.db.get_value(
		"Employee",
		{"status": "Active", "relieving_date": ["is", "not set"]},
		"name",
		order_by="creation asc",
	)
	if not name:
		raise unittest.SkipTest("No active employee on this site to test against")
	return name


def _get_value_with_model(model):
	"""A frappe.db.get_value stand-in that answers only the process model lookup.

	Every other lookup goes to the real method, because frappe.db.exists and the document
	layer call get_value themselves and would otherwise be answered with the model name.
	"""
	real = frappe.db.get_value

	def get_value(doctype, *args, **kwargs):
		if doctype == "BPMN Process Model":
			return model
		return real(doctype, *args, **kwargs)

	return get_value


class TestDeleteSchedulesNotReturned(FrappeTestCase):
	def setUp(self):
		self.employee = _an_active_employee()
		self.shift = _an_operations_shift()

		self.resumption_date = add_days(today(), 30)
		self.before = add_days(self.resumption_date, -1)
		self.on = self.resumption_date
		self.after = add_days(self.resumption_date, 1)
		self.well_after = add_days(self.resumption_date, 20)

		for date in (self.before, self.on, self.after, self.well_after):
			frappe.db.delete("Employee Schedule", {"employee": self.employee, "date": date})

	def _schedule(self, date):
		schedule = frappe.get_doc({
			"doctype": "Employee Schedule",
			"employee": self.employee,
			"date": date,
			"shift": self.shift.name,
			"site": self.shift.site,
			"project": self.shift.project,
			"employee_availability": "Working",
			"shift_type": self.shift.shift_type,
			"roster_type": "Basic",
		})
		schedule.flags.ignore_permissions = True
		schedule.insert()
		return schedule

	def _exists(self, date):
		return bool(frappe.db.exists("Employee Schedule", {"employee": self.employee, "date": date}))

	# ------------------------------------------------- the date it clears from

	def test_the_resumption_date_itself_is_cleared(self):
		# The first day they were expected and did not appear is a day nobody will work.
		self._schedule(self.on)
		self._schedule(self.after)

		delete_employee_schedules_from(self.employee, self.resumption_date)

		self.assertFalse(self._exists(self.on))
		self.assertFalse(self._exists(self.after))

	def test_days_they_were_legitimately_on_leave_are_kept(self):
		# The old rule cleared a fixed seven days from today, which removed days before the
		# resumption date that nobody has any reason to re-staff.
		self._schedule(self.before)
		self._schedule(self.on)

		delete_employee_schedules_from(self.employee, self.resumption_date)

		self.assertTrue(self._exists(self.before))
		self.assertFalse(self._exists(self.on))

	def test_everything_past_the_seventh_day_is_cleared_too(self):
		# The old rule stopped after seven days and left the rest rostered to someone who is
		# not coming back.
		self._schedule(self.well_after)

		delete_employee_schedules_from(self.employee, self.resumption_date)

		self.assertFalse(self._exists(self.well_after))

	# --------------------------------------------------- finding the resumption date

	def test_it_reads_the_latest_approved_leave_application(self):
		found = latest_resumption_date(self.employee)
		expected = frappe.db.get_value(
			"Leave Application",
			{
				"employee": self.employee,
				"status": "Approved",
				"docstatus": 1,
				"resumption_date": ["is", "set"],
			},
			"resumption_date",
			order_by="to_date desc, modified desc",
		)

		self.assertEqual(found, expected)

	def test_an_employee_with_no_such_leave_gets_no_date(self):
		employee_without = frappe.db.sql(
			"""
			SELECT e.name FROM `tabEmployee` e
			WHERE e.status = 'Active'
			AND NOT EXISTS (
				SELECT 1 FROM `tabLeave Application` la
				WHERE la.employee = e.name AND la.status = 'Approved'
				AND la.docstatus = 1 AND la.resumption_date IS NOT NULL
			)
			LIMIT 1
			""",
			as_dict=True,
		)
		if not employee_without:
			self.skipTest("Every active employee on this site has a resumption date")

		self.assertIsNone(latest_resumption_date(employee_without[0].name))

	# ------------------------------------------------------------- the queued job

	def test_the_job_clears_and_then_rechecks(self):
		self._schedule(self.on)
		calls = []

		def fake_start_process(*args, **kwargs):
			# Record the session user at the moment the process starts, and whether the
			# schedule was already gone by then.
			calls.append((args, kwargs, frappe.session.user, self._exists(self.on)))

		user_before = frappe.session.user
		with patch(
			"processa.processa_engine.instances.starting.start_process",
			side_effect=fake_start_process,
		), patch.object(
			frappe.db, "get_value", side_effect=_get_value_with_model("A Process Model")
		) as get_value:
			clear_schedules_for_non_return(self.employee, self.resumption_date)

		self.assertFalse(self._exists(self.on))
		self.assertEqual(len(calls), 1)
		args, kwargs, user_during, schedule_existed = calls[0]
		self.assertEqual(args, ("A Process Model",))
		self.assertEqual(
			kwargs, {"initial_data": frappe.as_json({"projects": [self.shift.project]})}
		)
		self.assertEqual(user_during, "Administrator")
		self.assertFalse(schedule_existed)
		self.assertEqual(frappe.session.user, user_before)
		get_value.assert_any_call(
			"BPMN Process Model",
			{"process_id": POST_SCHEDULER_CHECKER_PROCESS_ID, "is_active": 1},
			"name",
		)

	def test_nothing_deleted_means_no_checker_run(self):
		with patch(
			"processa.processa_engine.instances.starting.start_process"
		) as start_process, patch.object(
			frappe.db, "get_value", side_effect=_get_value_with_model("A Process Model")
		):
			clear_schedules_for_non_return(self.employee, self.resumption_date)

		start_process.assert_not_called()

	def test_no_active_map_means_schedules_deleted_and_no_checker_run(self):
		# A site where the map is not imported or not active returns no model name.
		self._schedule(self.on)

		with patch(
			"processa.processa_engine.instances.starting.start_process"
		) as start_process, patch.object(
			frappe.db, "get_value", side_effect=_get_value_with_model(None)
		):
			clear_schedules_for_non_return(self.employee, self.resumption_date)

		self.assertFalse(self._exists(self.on))
		start_process.assert_not_called()

	# ---------------------------------------------------------------- the trigger

	def test_the_status_change_queues_the_cleanup(self):
		employee = frappe.get_doc("Employee", self.employee)
		if not latest_resumption_date(self.employee):
			self.skipTest("This employee has no approved leave carrying a resumption date")

		# WI-005236: never earlier than today, so past records are never touched.
		expected_from_date = max(getdate(latest_resumption_date(self.employee)), getdate(today()))
		enqueued = []
		original = frappe.enqueue
		frappe.enqueue = lambda method, **kwargs: enqueued.append((method, kwargs))
		try:
			employee.clear_schedules_for_non_return()
		finally:
			frappe.enqueue = original

		self.assertEqual(len(enqueued), 1)
		method, kwargs = enqueued[0]
		self.assertIs(method, clear_schedules_for_non_return)
		self.assertEqual(kwargs["employee"], self.employee)
		self.assertEqual(getdate(kwargs["from_date"]), expected_from_date)

	def test_no_resumption_date_clears_from_today(self):
		employee_without = frappe.db.sql(
			"""
			SELECT e.name FROM `tabEmployee` e
			WHERE e.status = 'Active'
			AND NOT EXISTS (
				SELECT 1 FROM `tabLeave Application` la
				WHERE la.employee = e.name AND la.status = 'Approved'
				AND la.docstatus = 1 AND la.resumption_date IS NOT NULL
			)
			LIMIT 1
			""",
			as_dict=True,
		)
		if not employee_without:
			self.skipTest("Every active employee on this site has a resumption date")

		employee = frappe.get_doc("Employee", employee_without[0].name)

		enqueued = []
		original = frappe.enqueue
		frappe.enqueue = lambda method, **kwargs: enqueued.append(kwargs)
		try:
			employee.clear_schedules_for_non_return()
		finally:
			frappe.enqueue = original

		# WI-005236: with no resumption date the clearing still happens, from today.
		self.assertEqual(len(enqueued), 1)
		self.assertEqual(getdate(enqueued[0]["from_date"]), getdate(today()))

	def test_the_status_is_spelled_the_way_the_app_defines_it(self):
		"""The constant matches the option one_fm's own property setter installs.

		Asserted against the definition in code rather than against frappe.get_meta, because
		the option reaches the Select through a property setter and a site whose property
		setters have not been applied yet would fail on its own configuration rather than on
		anything this story changed. A mismatch here, by contrast, means the trigger below can
		never fire - the comparison would silently never match.
		"""
		from one_fm.custom.property_setter.employee import get_employee_properties

		status_options = [
			entry["value"]
			for entry in get_employee_properties()
			if entry["field_name"] == "status" and entry["property"] == "options"
		]

		self.assertTrue(status_options, "no options property setter defined for Employee.status")
		self.assertIn(NOT_RETURNED_FROM_LEAVE, status_options[0].split("\n"))

class TestClearRosterForNonReturn(FrappeTestCase):
	"""WI-005236: Employee Schedules and Shift Assignments of a non-returning employee."""

	# These tests build their own employee, schedules and assignments with raw inserts
	# (no controller hooks, no link checks) so they do not depend on what data the test site
	# happens to hold. Everything is removed again in the cleanup.

	def setUp(self):
		self.employee = "WI005236-EMP"
		self.shift = frappe._dict(
			name="WI005236-SHIFT",
			site="WI005236-SITE",
			project="WI005236-PROJECT",
			shift_type="WI005236-SHIFT-TYPE",
		)
		self.past = add_days(today(), -3)
		self.future = add_days(today(), 3)
		self.far = add_days(today(), 20)
		self.addCleanup(self._remove_everything)
		self._remove_everything()
		_raw_insert(
			"Employee",
			name=self.employee,
			employee_name="WI005236 Test Employee",
			first_name="WI005236",
			status="Active",
		)

	def _remove_everything(self):
		for doctype in ("Employee Checkin", "Shift Assignment", "Employee Schedule"):
			frappe.db.delete(doctype, {"employee": self.employee})
		frappe.db.delete("Employee", {"name": self.employee})
		frappe.db.delete("Post Scheduler Checker", {"name": self._todays_checker_name()})

	def _todays_checker_name(self):
		# The name the Post Scheduler Checker autoname gives today's checker for a project.
		return f"{self.shift.project}-{getdate(today())}"

	def _schedule(self, date):
		return _raw_insert(
			"Employee Schedule",
			employee=self.employee,
			date=date,
			shift=self.shift.name,
			site=self.shift.site,
			project=self.shift.project,
			employee_availability="Working",
			shift_type=self.shift.shift_type,
			roster_type="Basic",
		)

	def _shift_assignment(self, start_date):
		"""A submitted Shift Assignment."""
		return _raw_insert(
			"Shift Assignment",
			employee=self.employee,
			employee_name="WI005236 Test Employee",
			shift_type=self.shift.shift_type,
			start_date=start_date,
			end_date=start_date,
			status="Active",
			shift=self.shift.name,
			site=self.shift.site,
			project=self.shift.project,
			roster_type="Basic",
			docstatus=1,
		).name

	def _checkin(self, shift_assignment):
		return _raw_insert(
			"Employee Checkin",
			employee=self.employee,
			log_type="IN",
			time=now_datetime(),
			shift_assignment=shift_assignment,
			skip_auto_attendance=1,
		).name

	def _exists(self, date):
		return bool(frappe.db.exists("Employee Schedule", {"employee": self.employee, "date": date}))

	def _docstatus(self, name):
		return frappe.db.get_value("Shift Assignment", name, "docstatus")

	def _run_job(self):
		"""The nightly job, with the commit disabled so the test data can be rolled back and
		with the roster checker replaced. Returns the checker mock."""
		with patch("one_fm.overrides.employee.run_roster_checker") as checker, patch.object(
			frappe.db, "commit"
		):
			clear_roster_for_non_returned_employees()
		return checker

	def _run_helper(self, from_date):
		with patch("one_fm.overrides.employee.run_roster_checker") as checker, patch.object(
			frappe.db, "commit"
		):
			result = clear_roster_for_non_return(self.employee, from_date)
		return result, checker

	def test_set_value_status_job_clears_future_and_keeps_past(self):
		# AC1, AC4: the nightly Server Script changes the status with db.set_value.
		past_schedule = self._schedule(self.past)
		future_schedule = self._schedule(self.future)
		past_sa = self._shift_assignment(self.past)
		today_sa = self._shift_assignment(today())
		future_sa = self._shift_assignment(self.future)

		frappe.db.set_value("Employee", self.employee, "status", NOT_RETURNED_FROM_LEAVE)
		checker = self._run_job()

		self.assertTrue(frappe.db.exists("Employee Schedule", past_schedule.name))
		self.assertFalse(frappe.db.exists("Employee Schedule", future_schedule.name))
		self.assertEqual(self._docstatus(past_sa), 1)
		self.assertEqual(self._docstatus(today_sa), 2)
		self.assertEqual(self._docstatus(future_sa), 2)
		# No checker for today exists yet for this project, so the 04:10 run will build it over
		# the cleared roster and the job does not rebuild it (no second assignment).
		checker.assert_called_once()
		self.assertNotIn(self.shift.project, checker.call_args[0][0])

	def test_shift_assignment_with_a_checkin_is_not_cancelled(self):
		# AC2
		worked = self._shift_assignment(self.future)
		unworked = self._shift_assignment(self.far)
		self._checkin(worked)

		self._run_helper(today())

		self.assertEqual(self._docstatus(worked), 1)
		self.assertEqual(self._docstatus(unworked), 2)

	def test_active_employee_is_untouched(self):
		# AC5: the job only looks at Not Returned from Leave.
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "status"), "Active")
		future_schedule = self._schedule(self.future)
		future_sa = self._shift_assignment(self.future)

		self._run_job()

		self.assertTrue(frappe.db.exists("Employee Schedule", future_schedule.name))
		self.assertEqual(self._docstatus(future_sa), 1)

	def test_running_the_job_twice_changes_nothing_more(self):
		# AC6: the first run clears whoever is already in the status; a repeat does nothing.
		self._schedule(self.future)
		future_sa = self._shift_assignment(self.future)
		past_sa = self._shift_assignment(self.past)
		frappe.db.set_value("Employee", self.employee, "status", NOT_RETURNED_FROM_LEAVE)

		first_checker = self._run_job()
		after_first = (
			self._exists(self.future), self._docstatus(future_sa), self._docstatus(past_sa)
		)
		second_checker = self._run_job()
		after_second = (
			self._exists(self.future), self._docstatus(future_sa), self._docstatus(past_sa)
		)

		self.assertEqual(after_first, (False, 2, 1))
		self.assertEqual(after_second, after_first)
		first_checker.assert_called()
		second_checker.assert_called_once_with(set())

	def test_form_save_to_the_status_clears_the_roster(self):
		# AC3: a manual change on the form gives the same result as the job.
		past_schedule = self._schedule(self.past)
		future_schedule = self._schedule(self.future)
		future_sa = self._shift_assignment(self.future)
		past_sa = self._shift_assignment(self.past)

		frappe.db.set_value("Employee", self.employee, "status", NOT_RETURNED_FROM_LEAVE)
		employee = frappe.get_doc("Employee", self.employee)

		# A full Employee.save() drags in user, notification and validation side effects that
		# need a fully built employee, so this drives the method on_update calls for the status
		# change, with the queue replaced by running the queued job at once.
		def run_now(method, **kwargs):
			method(kwargs["employee"], kwargs["from_date"])

		with patch("one_fm.overrides.employee.latest_resumption_date", return_value=None), patch(
			"one_fm.overrides.employee.run_roster_checker"
		), patch.object(frappe, "enqueue", side_effect=run_now), patch.object(frappe.db, "commit"):
			employee.clear_schedules_for_non_return()

		self.assertTrue(frappe.db.exists("Employee Schedule", past_schedule.name))
		self.assertFalse(frappe.db.exists("Employee Schedule", future_schedule.name))
		self.assertEqual(self._docstatus(future_sa), 2)
		self.assertEqual(self._docstatus(past_sa), 1)

	def test_mutation_removing_the_cancel_leaves_the_assignment_submitted(self):
		# Mutation check: with the Shift Assignment cancel replaced by a no-op the assertion on
		# docstatus fails, so the tests above really do depend on the cancel.
		future_sa = self._shift_assignment(self.future)

		with patch("one_fm.overrides.employee.cancel_shift_assignment"):
			self._run_helper(today())
		self.assertEqual(self._docstatus(future_sa), 1, "cancel removed: still submitted")

		self._run_helper(today())
		self.assertEqual(self._docstatus(future_sa), 2, "cancel in place: cancelled")


	def test_job_rechecks_a_project_whose_checker_for_today_already_exists(self):
		# The job finished after the 04:10 run: today's checker is stale, so it is rebuilt.
		_raw_insert(
			"Post Scheduler Checker",
			name=self._todays_checker_name(),
			project=self.shift.project,
			check_date=today(),
		)
		self._schedule(self.future)
		frappe.db.set_value("Employee", self.employee, "status", NOT_RETURNED_FROM_LEAVE)

		checker = self._run_job()

		checker.assert_called_once()
		self.assertIn(self.shift.project, checker.call_args[0][0])

	def test_a_refused_cancel_does_not_undo_the_other_cancels(self):
		# One Shift Assignment that HRMS refuses to cancel (for example an Attendance on that
		# date) must not roll back the ones that were cancelled, and its reason must be logged.
		refused = self._shift_assignment(self.future)
		accepted = self._shift_assignment(self.far)
		frappe.db.set_value("Employee", self.employee, "status", NOT_RETURNED_FROM_LEAVE)

		real_cancel = employee_module.cancel_shift_assignment

		def cancel(name):
			if name == refused:
				frappe.throw("Cannot cancel Shift Assignment: linked to Attendance")
			real_cancel(name)

		with patch("one_fm.overrides.employee.cancel_shift_assignment", side_effect=cancel):
			self._run_job()

		self.assertEqual(self._docstatus(refused), 1)
		self.assertEqual(self._docstatus(accepted), 2)
		self.assertTrue(
			frappe.db.exists(
				"Error Log", {"method": f"WI-005236: could not cancel Shift Assignment {refused}"}
			)
		)
