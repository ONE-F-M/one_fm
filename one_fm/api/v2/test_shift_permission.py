# Copyright (c) 2026, ONE FM and contributors
# See license.txt

import unittest
from datetime import datetime, time, timedelta
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, today

from one_fm.api.v1 import configuration
from one_fm.api.v2 import shift_permission as api
from one_fm.operations.doctype.shift_permission import shift_permission as controller
from one_fm.patches.v15_0 import add_shift_permission_app_service

REQUESTER = "sp-api-requester@example.com"
APPROVER = "sp-api-approver@example.com"
OUTSIDER = "sp-api-outsider@example.com"
NO_EMPLOYEE = "sp-api-no-employee@example.com"
SERVICE = "Shift Permission"


def _call(method, *args, **kwargs):
	frappe.local.response = frappe._dict()
	method(*args, **kwargs)
	return frappe.local.response


def _make_user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": email.split("@")[0],
				"send_welcome_email": 0,
				"roles": [{"role": role} for role in roles],
			}
		).insert(ignore_permissions=True)
	else:
		frappe.get_doc("User", email).add_roles(*roles)
	return email


def _pushes(enqueue):
	"""The push jobs queued through a mocked frappe.enqueue, as (employee, title) pairs."""
	return [
		(c.kwargs["employee"], c.kwargs["title"])
		for c in enqueue.call_args_list
		if c.args and c.args[0] is controller.send_shift_permission_push
	]


class TestShiftPermissionAPI(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# The approval flow and the patch commit or reload; keep every write inside the class rollback.
		for target in ("frappe.db.commit", "frappe.reload_doc"):
			patcher = patch(target)
			patcher.start()
			cls.addClassCleanup(patcher.stop)

		# A real Shift Assignment, so the shift and approver lookups run unmocked.
		fixture = frappe.db.sql(
			"""
			select sa.name as shift_assignment, sa.employee, sa.shift_type, e.reports_to as approver
			from `tabShift Assignment` sa
			join `tabEmployee` e on e.name = sa.employee
			join `tabEmployee` r on r.name = e.reports_to
			where sa.docstatus = 1 and e.status = 'Active' and r.status = 'Active'
				and sa.shift is not null and sa.shift_type is not null
			order by sa.start_date desc
			limit 1
			""",
			as_dict=True,
		)
		if not fixture:
			raise unittest.SkipTest("needs a Shift Assignment for an employee with a reports_to")
		cls.fx = fixture[0]
		outsider = frappe.get_all(
			"Employee",
			filters={"status": "Active", "name": ["not in", [cls.fx.employee, cls.fx.approver]]},
			pluck="name",
			limit=1,
		)
		if not outsider:
			raise unittest.SkipTest("needs a third active employee")
		cls.outsider = outsider[0]

		# ERPNext's validate_employee_role strips the Employee role from a user with no
		# linked Employee, so link first and grant the roles after.
		for user in (REQUESTER, APPROVER, OUTSIDER, NO_EMPLOYEE):
			_make_user(user, [])
		for employee, user in ((cls.fx.employee, REQUESTER), (cls.fx.approver, APPROVER), (cls.outsider, OUTSIDER)):
			frappe.db.set_value("Employee", {"user_id": user}, "user_id", None, update_modified=False)
			frappe.db.set_value("Employee", employee, {"user_id": user, "fcm_token": None}, update_modified=False)
		frappe.db.set_value("Employee", cls.fx.employee, "shift_working", 1, update_modified=False)
		for user, roles in (
			(REQUESTER, ["Employee"]),
			(APPROVER, ["Employee", "Shift Supervisor"]),
			(OUTSIDER, ["Employee"]),
		):
			frappe.get_doc("User", user).add_roles(*roles)

		# Move the assignment to tomorrow: not a past date, and no attendance yet.
		cls.date = add_days(today(), 1)
		start_time, end_time = frappe.db.get_value("Shift Type", cls.fx.shift_type, ["start_time", "end_time"])
		start = datetime.combine(getdate(cls.date), time()) + start_time
		end = datetime.combine(getdate(cls.date), time()) + end_time
		if end <= start:
			end += timedelta(days=1)
		frappe.db.set_value(
			"Shift Assignment",
			cls.fx.shift_assignment,
			{"start_date": cls.date, "end_date": cls.date, "start_datetime": start, "end_datetime": end},
		)
		frappe.db.delete("Shift Permission", {"employee": cls.fx.employee, "date": cls.date})
		frappe.db.delete("Attendance", {"employee": cls.fx.employee, "attendance_date": cls.date})

	def setUp(self):
		# Each test starts from the class fixture: a request made in one test must not make
		# the next one a duplicate.
		frappe.db.savepoint("shift_permission_api_test")
		self.addCleanup(frappe.db.rollback, save_point="shift_permission_api_test")
		enqueue = patch("frappe.enqueue")
		self.enqueue = enqueue.start()
		self.addCleanup(enqueue.stop)

	def _create(self, **overrides):
		payload = {"date": self.date, "log_type": "IN", "reason": "Traffic", "arrival_time": "10:30:00"}
		payload.update(overrides)
		with self.set_user(REQUESTER):
			return _call(api.create_shift_permission, **payload)

	def _count(self):
		return frappe.db.count("Shift Permission", {"employee": self.fx.employee})

	# AC-2
	def test_form_defaults_are_the_users_own(self):
		with self.set_user(REQUESTER):
			result = _call(api.get_form_defaults)
		self.assertEqual(result.status_code, 200)
		self.assertEqual(result.data["employee"], self.fx.employee)
		self.assertEqual(result.data["log_types"], ["IN", "OUT"])
		# Only what the desk form shows.
		self.assertNotIn("department", result.data)

	def test_user_without_employee_is_refused(self):
		with self.set_user(NO_EMPLOYEE):
			self.assertEqual(_call(api.get_form_defaults).status_code, 403)
			self.assertEqual(_call(api.list_shift_permissions).status_code, 403)

	# AC-3
	def test_shift_details_for_the_selected_date(self):
		with self.set_user(REQUESTER):
			result = _call(api.get_shift_details, self.date)
			self.assertEqual(result.status_code, 200, result.get("error"))
			self.assertEqual(result.data["shift_assignment"], self.fx.shift_assignment)
			self.assertIn("roster_type", result.data)
			self.assertEqual(
				result.data["approver_name"], frappe.db.get_value("Employee", self.fx.approver, "employee_name")
			)
			self.assertEqual(_call(api.get_shift_details, add_days(self.date, 60)).status_code, 404)

	# AC-5
	def test_create_sends_for_review_and_pushes_the_approver(self):
		result = self._create()
		self.assertEqual(result.status_code, 201, result.get("error"))
		self.assertEqual(result.data["workflow_state"], "Pending Approver")
		self.assertEqual(result.data["message"], "Your Shift Permission has been submitted")
		doc = frappe.get_doc("Shift Permission", result.data["name"])
		self.assertEqual((doc.shift_supervisor, doc.assigned_shift), (self.fx.approver, self.fx.shift_assignment))
		self.assertEqual([employee for employee, _ in _pushes(self.enqueue)], [self.fx.approver])

	def test_submit_works_on_frappe_without_remove_ignore_permissions(self):
		# Frappe v15.111+: the whitelisted remove() takes no ignore_permissions; _remove() does.
		from frappe.desk.form import assign_to

		def new_remove(doctype, name, assign_to_user):
			return None

		with (
			patch.object(assign_to, "remove", side_effect=new_remove),
			patch.object(assign_to, "_remove", create=True) as private_remove,
		):
			result = self._create()
		self.assertEqual(result.status_code, 201, result.get("error"))
		private_remove.assert_called_once_with(
			"Shift Permission", result.data["name"], REQUESTER, ignore_permissions=False
		)

	# The desk rules
	def test_refused_requests_are_not_saved(self):
		before = self._count()
		cases = {
			"bad time": {"arrival_time": "half past ten"},
			"bad log type": {"log_type": "LATE"},
			"blank reason": {"reason": "  "},
			"past date": {"date": add_days(today(), -1)},
		}
		for label, overrides in cases.items():
			self.assertIn(self._create(**overrides).status_code, (400, 404), label)
		self.assertEqual(self._count(), before, "a refused request must not be saved")

	# AC-4, as the desk has it: the time of the log type is what the user picked, and when
	# none is sent the DocType default (Now) fills it, as the desk form shows it pre-filled.
	def test_time_follows_the_log_type_and_defaults_like_the_desk(self):
		result = self._create(log_type="OUT", arrival_time="10:30:00", leaving_time="16:00:00")
		self.assertEqual(result.status_code, 201, result.get("error"))
		self.assertEqual(
			str(frappe.db.get_value("Shift Permission", result.data["name"], "leaving_time")), "16:00:00"
		)

		frappe.db.delete("Shift Permission", {"name": result.data["name"]})
		result = self._create(arrival_time=None)
		self.assertEqual(result.status_code, 201, result.get("error"))
		self.assertTrue(frappe.db.get_value("Shift Permission", result.data["name"], "arrival_time"))

	def test_failed_workflow_step_leaves_nothing_behind(self):
		# The endpoint returns the error instead of raising it, so the request would commit a
		# half-done insert without the savepoint rollback.
		before = self._count()
		with patch.object(api, "apply_workflow", side_effect=frappe.ValidationError("workflow failed")):
			self.assertEqual(self._create().status_code, 400)
		self.assertEqual(self._count(), before)

	def test_second_request_for_the_same_shift_is_refused(self):
		self.assertEqual(self._create().status_code, 201)
		self.assertEqual(self._create().status_code, 400)

	# The shift and approver come from the Shift Assignment; the app cannot choose them.
	def test_approver_cannot_be_chosen_by_the_app(self):
		with self.set_user(REQUESTER):
			result = _call(
				frappe.call,
				api.create_shift_permission,
				date=self.date,
				log_type="IN",
				reason="Traffic",
				arrival_time="10:30:00",
				shift_supervisor=self.outsider,
				employee=self.outsider,
			)
		self.assertEqual(result.status_code, 201, result.get("error"))
		employee, approver = frappe.db.get_value(
			"Shift Permission", result.data["name"], ["employee", "shift_supervisor"]
		)
		self.assertEqual((employee, approver), (self.fx.employee, self.fx.approver))

	# AC-6
	def test_approver_approves_and_the_employee_is_pushed(self):
		name = self._create().data["name"]

		with self.set_user(APPROVER):
			waiting = _call(api.list_shift_permissions, view="to_approve")
			self.assertIn(name, [row["name"] for row in waiting.data])
			self.assertTrue(_call(api.get_shift_permission, name).data["can_approve"])

			self.enqueue.reset_mock()
			result = _call(api.approve_shift_permission, name)

		self.assertEqual(result.status_code, 200, result.get("error"))
		doc = frappe.get_doc("Shift Permission", name)
		self.assertEqual((doc.workflow_state, doc.docstatus), ("Approved", 1))
		self.assertEqual([employee for employee, _ in _pushes(self.enqueue)], [self.fx.employee])

	def test_approve_backdates_the_checkin_without_writing_it_again(self):
		# after_insert commits the check-in and queues a worker that updates the same row, so a
		# db_set after the insert re-reads it FOR UPDATE and fails with MariaDB 1020 when the
		# worker wins. The back-dated creation and actual_time must go in with the insert.
		from one_fm.overrides.employee_checkin import EmployeeCheckinOverride

		frappe.db.delete("Employee Checkin", {"shift_assignment": self.fx.shift_assignment})
		name = self._create().data["name"]
		with (
			self.set_user(APPROVER),
			patch.object(EmployeeCheckinOverride, "db_set", side_effect=AssertionError("check-in rewritten")),
		):
			result = _call(api.approve_shift_permission, name)
		self.assertEqual(result.status_code, 200, result.get("error"))

		checkin = frappe.db.get_value(
			"Employee Checkin", {"shift_permission": name}, ["log_type", "time", "creation", "actual_time"], as_dict=True
		)
		self.assertTrue(checkin, "the approval must create the check-in")
		start = frappe.db.get_value("Shift Assignment", self.fx.shift_assignment, "start_datetime")
		self.assertEqual((checkin.log_type, checkin.time, checkin.actual_time), ("IN", start, start))
		self.assertEqual(checkin.creation, start)

	def test_failed_write_after_a_commit_reports_the_real_error(self):
		# The Approve side effects commit, which releases the savepoint; rolling back to it then
		# raised "SAVEPOINT does not exist" (1305) and the app got a 500 instead of the error.
		real_rollback = frappe.db.rollback
		full_rollbacks = []

		def rollback(*, save_point=None):
			if save_point:
				return real_rollback(save_point=save_point)
			# Do not end the test transaction; record that a full rollback was asked for.
			full_rollbacks.append(True)

		def commit_then_fail(doc, action):
			frappe.db.release_savepoint(api.SAVEPOINT)
			raise frappe.ValidationError("failed after a commit")

		name = self._create().data["name"]
		with (
			self.set_user(APPROVER),
			patch.object(frappe.db, "rollback", side_effect=rollback),
			patch.object(api, "apply_workflow", side_effect=commit_then_fail),
		):
			result = _call(api.approve_shift_permission, name)
		self.assertEqual(result.status_code, 400, result.get("error"))
		self.assertIn("failed after a commit", result.error)
		self.assertEqual(full_rollbacks, [True])

	def test_approver_rejects_and_cannot_act_twice(self):
		name = self._create().data["name"]
		with self.set_user(APPROVER):
			self.enqueue.reset_mock()
			self.assertEqual(_call(api.reject_shift_permission, name).status_code, 200)
			self.assertEqual(_call(api.approve_shift_permission, name).status_code, 400)
		self.assertEqual(frappe.db.get_value("Shift Permission", name, "workflow_state"), "Rejected")
		self.assertEqual([employee for employee, _ in _pushes(self.enqueue)], [self.fx.employee])

	def test_only_the_approver_can_act(self):
		name = self._create().data["name"]
		with self.set_user(REQUESTER):
			self.assertFalse(_call(api.get_shift_permission, name).data["can_approve"])
			self.assertEqual(_call(api.approve_shift_permission, name).status_code, 403)
		with self.set_user(OUTSIDER):
			self.assertEqual(_call(api.get_shift_permission, name).status_code, 403)
			self.assertEqual(_call(api.approve_shift_permission, name).status_code, 403)
			self.assertEqual(_call(api.reject_shift_permission, name).status_code, 403)
		self.assertEqual(frappe.db.get_value("Shift Permission", name, "workflow_state"), "Pending Approver")

	def test_missing_request_is_404(self):
		with self.set_user(REQUESTER):
			self.assertEqual(_call(api.get_shift_permission, "SP-NOT-THERE").status_code, 404)
			self.assertEqual(_call(api.approve_shift_permission, "SP-NOT-THERE").status_code, 404)

	def test_lists_are_scoped_to_the_user(self):
		name = self._create().data["name"]
		with self.set_user(REQUESTER):
			self.assertIn(name, [row["name"] for row in _call(api.list_shift_permissions).data])
			self.assertNotIn(
				name, [row["name"] for row in _call(api.list_shift_permissions, view="to_approve").get("data") or []]
			)
		with self.set_user(OUTSIDER):
			self.assertNotIn(
				name, [row["name"] for row in _call(api.list_shift_permissions, view="to_approve").get("data") or []]
			)
			self.assertEqual(_call(api.list_shift_permissions, view="everything").status_code, 400)

	def test_list_filters_by_posted_date_log_type_and_status(self):
		name = self._create().data["name"]

		def names(**filters):
			return [row["name"] for row in _call(api.list_shift_permissions, **filters).get("data") or []]

		with self.set_user(REQUESTER):
			self.assertIn(name, names(from_date=today(), to_date=today(), log_type="IN", status=api.PENDING))
			self.assertNotIn(name, names(from_date=add_days(today(), -30), to_date=add_days(today(), -1)))
			self.assertNotIn(name, names(log_type="OUT"))
			self.assertNotIn(name, names(status="Approved"))
			self.assertEqual(
				_call(api.list_shift_permissions, from_date=today(), to_date=add_days(today(), -1)).status_code,
				400,
			)
			self.assertEqual(_call(api.list_shift_permissions, status="Everything").status_code, 400)
			self.assertEqual(_call(api.list_shift_permissions, log_type="LATE").status_code, 400)
		with self.set_user(APPROVER):
			self.assertIn(name, names(view="to_approve", from_date=today(), to_date=today()))
			self.assertNotIn(
				name, names(view="to_approve", from_date=add_days(today(), -30), to_date=add_days(today(), -1))
			)

	# Push delivery
	def test_push_failure_is_logged_not_raised(self):
		with patch.object(controller, "send_push_notification", side_effect=Exception("firebase down")), patch(
			"frappe.log_error"
		) as log_error:
			controller.send_shift_permission_push(self.fx.employee, "t", "b", "SP-0001")
		log_error.assert_called_once()

	def test_push_opens_the_request(self):
		with patch.object(controller, "send_push_notification") as send:
			controller.send_shift_permission_push(self.fx.employee, "t", "b", "SP-0001")
		self.assertEqual(send.call_args.kwargs["data"], {"url": "/app/shift-permission/SP-0001"})


# AC-1
class TestShiftPermissionTile(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for target in ("frappe.db.commit", "frappe.reload_doc"):
			patcher = patch(target)
			patcher.start()
			cls.addClassCleanup(patcher.stop)

		add_shift_permission_app_service.execute()
		cls.users = {}
		for shift_working in (0, 1):
			row = frappe.get_all(
				"Employee",
				filters={"status": "Active", "user_id": ["is", "set"], "shift_working": shift_working},
				pluck="user_id",
				limit=1,
			)
			if not row:
				raise unittest.SkipTest("needs a shift-working and a non-shift employee with a user")
			cls.users[shift_working] = row[0]

	def _tiles(self, method):
		data = _call(method).data
		rows = data["service_detail"] if isinstance(data, dict) else data
		return [row.get("name") or row.get("service") for row in rows]

	def test_non_shift_employee_does_not_see_the_tile(self):
		with self.set_user(self.users[0]):
			self.assertNotIn(SERVICE, self._tiles(configuration.app_service))
			self.assertNotIn(SERVICE, self._tiles(configuration.user_app_service))

	def test_shift_employee_gets_the_tile(self):
		with self.set_user(self.users[1]):
			self.assertIn(SERVICE, self._tiles(configuration.app_service))
			self.assertIn(SERVICE, self._tiles(configuration.user_app_service))
