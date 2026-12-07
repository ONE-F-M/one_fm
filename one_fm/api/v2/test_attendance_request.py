# Copyright (c) 2026, ONE FM and contributors
# See license.txt

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

from one_fm.api.api import push_notification_to_employee
from one_fm.api.v2 import attendance_request as api
from one_fm.overrides import attendance_request as override

REQUESTER = "ar-api-requester@example.com"
APPROVER = "ar-api-approver@example.com"
OUTSIDER = "ar-api-outsider@example.com"
NO_EMPLOYEE = "ar-api-no-employee@example.com"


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
		if c.args and c.args[0] is override.send_attendance_request_push
	]


class TestAttendanceRequestAPI(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# Notification code commits; keep every fixture inside the class rollback.
		no_commit = patch("frappe.db.commit")
		no_commit.start()
		cls.addClassCleanup(no_commit.stop)

		employees = frappe.get_all(
			"Employee",
			filters={
				"status": "Active",
				"employee_name": ["is", "set"],
				"relieving_date": ["is", "not set"],
				"date_of_joining": ["<", add_days(today(), -1)],
			},
			fields=["name", "employee_name"],
			order_by="creation desc",
			limit=3,
		)
		if len(employees) < 3:
			raise unittest.SkipTest("needs three active employees")
		cls.requester, cls.approver, cls.outsider = employees

		# ERPNext's validate_employee_role strips the Employee role from a user with no
		# linked Employee, so link first and grant the roles after.
		for user in (REQUESTER, APPROVER, OUTSIDER, NO_EMPLOYEE):
			_make_user(user, [])
		for employee, user in ((cls.requester, REQUESTER), (cls.approver, APPROVER), (cls.outsider, OUTSIDER)):
			frappe.db.set_value("Employee", employee.name, {"user_id": user, "fcm_token": None}, update_modified=False)
		for user, roles in (
			(REQUESTER, ["Employee"]),
			(APPROVER, ["Employee", "Shift Supervisor"]),
			(OUTSIDER, ["Employee"]),
		):
			frappe.get_doc("User", user).add_roles(*roles)
		# reports_to is the approver lookup's first choice.
		frappe.db.set_value(
			"Employee", cls.requester.name, {"reports_to": cls.approver.name, "shift_working": 0}, update_modified=False
		)

	def setUp(self):
		enqueue = patch("frappe.enqueue")
		self.enqueue = enqueue.start()
		self.addCleanup(enqueue.stop)

	def _create(self, **overrides):
		payload = {"reason": "On Duty", "from_date": today(), "to_date": today(), "explanation": "Client site visit"}
		payload.update(overrides)
		with self.set_user(REQUESTER):
			return _call(api.create_attendance_request, **payload)

	def _count(self):
		return frappe.db.count("Attendance Request", {"employee": self.requester.name})

	# AC-1 and AC-2
	def test_form_defaults_are_the_users_own(self):
		with self.set_user(REQUESTER):
			result = _call(api.get_form_defaults)
		self.assertEqual(result.status_code, 200)
		self.assertEqual(result.data["employee"], self.requester.name)
		self.assertEqual(result.data["approver_name"], self.approver.employee_name)
		self.assertEqual(result.data["shift_working"], 0)
		self.assertEqual(result.data["reasons"], ["Work From Home", "On Duty"])

	def test_user_without_employee_is_refused(self):
		with self.set_user(NO_EMPLOYEE):
			self.assertEqual(_call(api.get_form_defaults).status_code, 403)

	def test_shift_is_dropped_for_non_shift_employees(self):
		shift_type = frappe.db.get_value("Shift Type", {}, "name")
		result = self._create(shift=shift_type)
		self.assertEqual(result.status_code, 201)
		self.assertFalse(frappe.db.get_value("Attendance Request", result.data["name"], "shift"))

	# AC-3
	def test_create_sends_for_approval_and_pushes_the_approver(self):
		result = self._create()
		self.assertEqual(result.status_code, 201, result.get("error"))
		self.assertEqual(result.data["workflow_state"], "Pending Approval")
		self.assertEqual(result.data["message"], "Your Attendance Request has been submitted")
		self.assertEqual(
			frappe.db.get_value("Attendance Request", result.data["name"], "approver_user"), APPROVER
		)
		self.assertIn(self.approver.name, [employee for employee, _ in _pushes(self.enqueue)])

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
			"Attendance Request", result.data["name"], REQUESTER, ignore_permissions=False
		)

	def test_desk_rules_still_apply(self):
		before = self._count()
		cases = {
			"past date": {"from_date": add_days(today(), -1)},
			"to before from": {"to_date": add_days(today(), -1), "from_date": today()},
			"bad reason": {"reason": "Holiday"},
			"no explanation": {"explanation": "  "},
		}
		for label, overrides in cases.items():
			self.assertEqual(self._create(**overrides).status_code, 400, label)
		self.assertEqual(self._count(), before, "a refused request must not be saved")

	# Half Day is hidden on the desk and approval marks whole days, so the app never sets it.
	def test_half_day_is_never_set(self):
		# Through frappe.call, as an HTTP request is: arguments the endpoint does not
		# declare are dropped, so an app that still sends half_day cannot set it.
		with self.set_user(REQUESTER):
			result = _call(
				frappe.call,
				api.create_attendance_request,
				reason="On Duty",
				from_date=today(),
				to_date=add_days(today(), 2),
				explanation="Client site visit",
				half_day=1,
				half_day_date=add_days(today(), 1),
			)
		self.assertEqual(result.status_code, 201, result.get("error"))
		half_day, half_day_date = frappe.db.get_value(
			"Attendance Request", result.data["name"], ["half_day", "half_day_date"]
		)
		self.assertFalse(half_day)
		self.assertFalse(half_day_date)

	# AC-5
	def test_approver_approves_and_the_employee_is_pushed(self):
		name = self._create().data["name"]

		with self.set_user(APPROVER):
			waiting = _call(api.list_attendance_requests, view="to_approve")
			self.assertIn(name, [row["name"] for row in waiting.data])
			self.assertTrue(_call(api.get_attendance_request, name).data["can_approve"])

			self.enqueue.reset_mock()
			result = _call(api.approve_attendance_request, name)

		self.assertEqual(result.status_code, 200, result.get("error"))
		doc = frappe.get_doc("Attendance Request", name)
		self.assertEqual((doc.workflow_state, doc.docstatus), ("Approved", 1))
		self.assertTrue(frappe.db.exists("Attendance", {"attendance_request": name, "attendance_date": today()}))
		self.assertEqual([employee for employee, _ in _pushes(self.enqueue)], [self.requester.name])

	def test_approver_rejects_and_cannot_act_twice(self):
		name = self._create().data["name"]
		with self.set_user(APPROVER):
			self.assertEqual(_call(api.reject_attendance_request, name).status_code, 200)
			self.assertEqual(_call(api.approve_attendance_request, name).status_code, 400)
		self.assertEqual(frappe.db.get_value("Attendance Request", name, "workflow_state"), "Rejected")

	def test_only_the_approver_can_act(self):
		name = self._create().data["name"]
		with self.set_user(REQUESTER):
			self.assertFalse(_call(api.get_attendance_request, name).data["can_approve"])
			self.assertEqual(_call(api.approve_attendance_request, name).status_code, 403)
		with self.set_user(OUTSIDER):
			self.assertEqual(_call(api.get_attendance_request, name).status_code, 403)
			self.assertEqual(_call(api.approve_attendance_request, name).status_code, 403)
			self.assertEqual(_call(api.reject_attendance_request, name).status_code, 403)
		self.assertEqual(frappe.db.get_value("Attendance Request", name, "workflow_state"), "Pending Approval")

	def test_lists_are_scoped_to_the_user(self):
		name = self._create().data["name"]
		with self.set_user(REQUESTER):
			self.assertIn(name, [row["name"] for row in _call(api.list_attendance_requests).data])
			self.assertNotIn(
				name, [row["name"] for row in _call(api.list_attendance_requests, view="to_approve").get("data") or []]
			)
		with self.set_user(OUTSIDER):
			self.assertNotIn(
				name, [row["name"] for row in _call(api.list_attendance_requests).get("data") or []]
			)
			self.assertEqual(_call(api.list_attendance_requests, view="everything").status_code, 400)

	def test_list_filters_by_posted_date_reason_and_status(self):
		name = self._create().data["name"]
		reason = frappe.db.get_value("Attendance Request", name, "reason")
		other_reason = next(r for r in api.REASONS if r != reason)

		def names(**filters):
			return [row["name"] for row in _call(api.list_attendance_requests, **filters).get("data") or []]

		with self.set_user(REQUESTER):
			self.assertIn(name, names(from_date=today(), to_date=today(), reason=reason, status=api.PENDING))
			self.assertNotIn(name, names(from_date=add_days(today(), -30), to_date=add_days(today(), -1)))
			self.assertNotIn(name, names(reason=other_reason))
			self.assertNotIn(name, names(status="Approved"))
			self.assertEqual(
				_call(api.list_attendance_requests, from_date=today(), to_date=add_days(today(), -1)).status_code,
				400,
			)
			self.assertEqual(_call(api.list_attendance_requests, status="Everything").status_code, 400)
		with self.set_user(APPROVER):
			self.assertIn(name, names(view="to_approve", from_date=today(), to_date=today()))
			self.assertNotIn(name, names(view="to_approve", from_date=add_days(today(), -30), to_date=add_days(today(), -1)))

	# Push delivery
	def test_push_failure_is_logged_not_raised(self):
		with patch.object(override, "push_notification_to_employee", side_effect=Exception("firebase down")), patch(
			"frappe.log_error"
		) as log_error:
			override.send_attendance_request_push(self.requester.name, "t", "b", "AR-0001")
		log_error.assert_called_once()

	def test_push_skips_employee_without_device(self):
		with patch("one_fm.api.api.messaging.send") as send:
			self.assertFalse(push_notification_to_employee(self.requester.name, "t", "b", "/x"))
		send.assert_not_called()
