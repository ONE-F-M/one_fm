# Copyright (c) 2026, ONE FM and contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate

EVENT_STAFF = "ES-TEST-EVENT-0001"
EMPLOYEE = "HR-EMP-TEST-EVENT"


class TestEventStaffScheduleExemption(FrappeTestCase):
	"""
	WI-005050: the Client Event process map must be able to rewrite an employee's
	schedule for the days of an event.

	The "Create Event Staff Schedules" script task runs as the Supervisor who submits
	the Event Staff record - Processa forbids ignore_permissions in a Server Script -
	so when the employee is already scheduled that day it reaches before_save as an
	ordinary user and is refused with "Only System Managers can edit Employee Schedule
	records directly". These tests pin the exemption, and pin that it cannot be claimed
	by anybody who simply sets the two event fields by hand.
	"""

	def _schedule(self, **overrides):
		"""An Employee Schedule in memory. Nothing is written: the exemption is decided
		from the document's own fields plus the Event Staff record it names."""
		doc = frappe.new_doc("Employee Schedule")
		doc.update({
			"employee": EMPLOYEE,
			"date": nowdate(),
			"roster_type": "Basic",
			"is_event_schedule": 1,
			"event_staff": EVENT_STAFF,
		})
		doc.update(overrides)
		return doc

	def _event_staff(self, employee=EMPLOYEE, start_date=None, end_date=None):
		return frappe._dict({
			"employee": employee,
			"start_date": start_date or nowdate(),
			"end_date": end_date or add_days(nowdate(), 1),
		})

	def _decide(self, schedule, event_staff, may_write=True):
		with patch.object(frappe.db, "get_value", return_value=event_staff), patch.object(
			frappe, "has_permission", return_value=may_write
		):
			return schedule._is_event_staff_schedule_update()

	def test_event_schedule_for_this_employee_and_date_is_exempt(self):
		"""The case the ticket reported: the event day already holds a Basic schedule."""
		self.assertTrue(self._decide(self._schedule(), self._event_staff()))

	def test_last_day_of_the_event_is_inside_the_window(self):
		"""The range is inclusive at both ends. A two day event must cover day two."""
		schedule = self._schedule(date=add_days(nowdate(), 1))

		self.assertTrue(self._decide(schedule, self._event_staff()))

	def test_event_staff_for_another_employee_is_refused(self):
		"""Naming somebody else's Event Staff record buys no exemption."""
		self.assertFalse(
			self._decide(self._schedule(), self._event_staff(employee="HR-EMP-SOMEBODY-ELSE"))
		)

	def test_date_before_the_event_is_refused(self):
		schedule = self._schedule(date=add_days(nowdate(), -1))

		self.assertFalse(self._decide(schedule, self._event_staff()))

	def test_date_after_the_event_is_refused(self):
		schedule = self._schedule(date=add_days(nowdate(), 5))

		self.assertFalse(self._decide(schedule, self._event_staff()))

	def test_user_who_may_not_write_the_event_staff_is_refused(self):
		"""The exemption follows the user's permission on the Event Staff record."""
		self.assertFalse(self._decide(self._schedule(), self._event_staff(), may_write=False))

	def test_missing_event_staff_record_is_refused(self):
		"""A dangling link resolves to nothing, and nothing is not an exemption."""
		self.assertFalse(self._decide(self._schedule(), None))

	def test_flag_without_a_linked_event_staff_is_refused(self):
		"""Ticking Is Event Schedule by hand is not enough."""
		schedule = self._schedule(event_staff=None)

		self.assertFalse(self._decide(schedule, self._event_staff()))

	def test_linked_event_staff_without_the_flag_is_refused(self):
		schedule = self._schedule(is_event_schedule=0)

		self.assertFalse(self._decide(schedule, self._event_staff()))

	def test_an_ordinary_schedule_is_still_refused(self):
		"""The guard itself is unchanged for everything that is not an event schedule."""
		schedule = self._schedule(is_event_schedule=0, event_staff=None)

		self.assertFalse(self._decide(schedule, self._event_staff()))


class TestEventStaffScheduleGuard(FrappeTestCase):
	"""before_save end to end, as a user who is not a System Manager."""

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def _ordinary_user(self):
		"""Somebody with no System Manager role, so the guard is actually exercised -
		Administrator would pass every one of these for the wrong reason."""
		for row in frappe.get_all(
			"User",
			filters={"enabled": 1, "name": ["not in", ["Administrator", "Guest"]]},
			pluck="name",
			limit=25,
		):
			if "System Manager" not in frappe.get_roles(row):
				return row
		self.skipTest("no enabled non-System-Manager user on this site")

	def _existing_schedule(self, **overrides):
		doc = frappe.new_doc("Employee Schedule")
		doc.update({
			"employee": EMPLOYEE,
			"date": nowdate(),
			"roster_type": "Basic",
			"employee_availability": "Client Event",
			"is_event_schedule": 1,
			"event_staff": EVENT_STAFF,
		})
		doc.update(overrides)
		doc.name = "TEST-EMPLOYEE-SCHEDULE-0001"
		# before_save only guards records that already exist.
		doc.set("__islocal", 0)
		return doc

	def _get_value(self, doctype, *args, **kwargs):
		"""Stand in for the Event Staff lookup, and leave the workflow_state lookups the
		other exemptions make answering None, which is what an unsaved state means."""
		if doctype == "Event Staff":
			return frappe._dict({
				"employee": EMPLOYEE,
				"start_date": nowdate(),
				"end_date": add_days(nowdate(), 1),
			})
		return None

	def test_supervisor_may_save_an_event_schedule(self):
		frappe.set_user(self._ordinary_user())
		schedule = self._existing_schedule()

		with patch.object(frappe.db, "get_value", side_effect=self._get_value), patch.object(
			frappe, "has_permission", return_value=True
		):
			schedule.before_save()

	def test_supervisor_still_may_not_save_an_ordinary_schedule(self):
		"""The regression guard: the exemption must not open the doctype up generally."""
		frappe.set_user(self._ordinary_user())
		schedule = self._existing_schedule(is_event_schedule=0, event_staff=None)

		with patch.object(frappe.db, "get_value", side_effect=self._get_value), patch.object(
			frappe, "has_permission", return_value=True
		):
			with self.assertRaises(frappe.ValidationError) as caught:
				schedule.before_save()

		self.assertIn("Only System Managers", str(caught.exception))
