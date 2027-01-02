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
from one_fm.utils import cancel_assignment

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


class RequestMap:
	"""Stands in for the Attendance Request Lifecycle map, which lives on the site."""

	def __init__(self, approver):
		self.approver = approver
		self.active = True
		self.refusal = None  # message of a map check that refuses the next step
		self.halts = False  # the engine stops on a fault and commits

	def on_doc_event(self, doc, method):
		if doc.doctype == api.DOCTYPE and method == "after_insert" and self.active:
			self.step(doc.name, workflow_state="Draft", approver=self.approver.name,
				approver_name=self.approver.employee_name, approver_user=APPROVER)
			doc.reload()

	def step(self, name, **values):
		frappe.db.set_value(api.DOCTYPE, name, values)
		if self.halts:
			frappe.db.release_savepoint(api.SAVEPOINT)
		if self.refusal:
			frappe.throw(self.refusal)

	def get_waiting_task(self, doctype, name, action):
		doc = frappe.db.get_value(doctype, name, ["workflow_state", "owner", "approver_user"], as_dict=True)
		user, actions = {
			"Draft": (doc.owner, (api.SUBMIT_ACTION,)),
			api.PENDING: (doc.approver_user, (api.APPROVE_ACTION, api.REJECT_ACTION)),
		}.get(doc.workflow_state, (None, ()))
		if self.active and user == frappe.session.user and action in actions:
			return {"name": name}

	def complete_waiting_task(self, task, action):
		state, docstatus = {
			api.SUBMIT_ACTION: (api.PENDING, 0),
			api.APPROVE_ACTION: ("Approved", 1),
			api.REJECT_ACTION: ("Rejected", 0),
		}[action]
		self.step(task["name"], workflow_state=state, docstatus=docstatus)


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
		self.map = RequestMap(self.approver)
		for patcher in (
			patch("frappe.enqueue"),
			patch("processa.processa_engine.triggers.on_doc_event", self.map.on_doc_event),
			patch.object(api, "get_waiting_task", self.map.get_waiting_task),
			patch.object(api, "complete_waiting_task", self.map.complete_waiting_task),
		):
			patcher.start()
			self.addCleanup(patcher.stop)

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
	def test_create_sends_for_approval_in_one_call(self):
		result = self._create()
		self.assertEqual(result.status_code, 201, result.get("error"))
		self.assertEqual(result.data["workflow_state"], "Pending Approval")
		self.assertEqual(result.data["message"], "Your Attendance Request has been submitted")
		self.assertEqual(
			frappe.db.get_value("Attendance Request", result.data["name"], "approver_user"), APPROVER
		)
		self.assertEqual(result.data["approver_name"], self.approver.employee_name)

	def test_cancel_assignment_works_on_frappe_without_remove_ignore_permissions(self):
		# Frappe v15.111+: the whitelisted remove() takes no ignore_permissions; _remove() does.
		from frappe.desk.form import assign_to

		with patch.object(assign_to, "_remove", create=True) as private_remove:
			cancel_assignment("Attendance Request", "AR-0001", REQUESTER)
		private_remove.assert_called_once_with("Attendance Request", "AR-0001", REQUESTER, ignore_permissions=False)

	def test_doctype_refuses_a_bad_reason_and_no_explanation(self):
		before = self._count()
		for overrides in ({"reason": "Holiday"}, {"explanation": "  "}, {"explanation": None}):
			self.assertEqual(self._create(**overrides).status_code, 400, overrides)
		self.assertEqual(self._count(), before, "a refused request must not be saved")

	def test_create_refused_by_the_map_leaves_nothing_behind(self):
		before = self._count()
		self.map.refusal = "past date"
		result = self._create()
		self.assertEqual(result.status_code, 400)
		self.assertIn("past date", result.error)
		self.assertEqual(self._count(), before)

	def test_create_without_a_running_map_leaves_nothing_behind(self):
		before = self._count()
		self.map.active = False
		self.assertEqual(self._create().status_code, 400)
		self.assertEqual(self._count(), before)

	def test_first_error_is_returned_when_the_savepoint_is_gone(self):
		self.map.refusal = "Reference ID"
		self.map.halts = True
		result = self._create()
		self.assertEqual(result.status_code, 400)
		self.assertIn("Reference ID", result.error)

	def test_refused_approval_changes_nothing(self):
		name = self._create().data["name"]
		self.map.refusal = "inactive"
		with self.set_user(APPROVER):
			result = _call(api.approve_attendance_request, name)
		self.assertEqual(result.status_code, 400)
		self.assertIn("inactive", result.error)
		self.assertEqual(
			frappe.db.get_value("Attendance Request", name, ["workflow_state", "docstatus"]), ("Pending Approval", 0)
		)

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
	def test_approver_approves(self):
		name = self._create().data["name"]

		with self.set_user(APPROVER):
			waiting = _call(api.list_attendance_requests, view="to_approve")
			self.assertIn(name, [row["name"] for row in waiting.data])
			self.assertTrue(_call(api.get_attendance_request, name).data["can_approve"])
			result = _call(api.approve_attendance_request, name)

		self.assertEqual(result.status_code, 200, result.get("error"))
		doc = frappe.get_doc("Attendance Request", name)
		self.assertEqual((doc.workflow_state, doc.docstatus), ("Approved", 1))
		self.assertEqual(result.data, {"name": name, "workflow_state": "Approved"})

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
