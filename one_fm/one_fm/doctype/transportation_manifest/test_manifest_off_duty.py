# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

"""Day Off / Leave riders on the daily manifest (HD 1990277).

A rider's seat comes from the standing bus card, so somebody on Day Off or approved leave
still appears on the day's manifest. The row is labelled, cannot be checked in and is not
counted as boarding.
"""

import frappe
from frappe import _
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, today

from one_fm.one_fm.doctype.transportation_manifest.transportation_manifest import (
	OFF_DUTY_DAY_OFF,
	OFF_DUTY_LEAVE,
	_crosses_midnight,
	off_duty_statuses,
	overnight_return_cards,
)
from one_fm.tests.utils import make_employee


class TestManifestOffDuty(FrappeTestCase):
	def setUp(self):
		self.date = getdate(today())
		self.working = make_employee("offduty_working@example.com").name
		self.day_off = make_employee("offduty_dayoff@example.com").name
		self.employees = [self.working, self.day_off]
		# Whatever the site already holds for these people today is not this test's data.
		for doctype in ("Employee Schedule", "Leave Application"):
			frappe.db.delete(doctype, {"employee": ["in", self.employees + [self._leaver()]]})
		self.vehicle = frappe.db.get_value("Vehicle", {}, "name") or self._vehicle()

	def tearDown(self):
		frappe.db.rollback()

	# ── fixtures ────────────────────────────────────────────────────────────

	def _leaver(self):
		if not hasattr(self, "_leaver_id"):
			self._leaver_id = make_employee("offduty_leave@example.com").name
		return self._leaver_id

	def _vehicle(self):
		return frappe.get_doc({
			"doctype": "Vehicle", "license_plate": "OFFDUTY-1", "one_fm_vehicle_category": "Owned",
			"make": "Toyota", "one_fm_vehicle_type": "Bus", "model": "Coaster", "last_odometer": 1,
			"fuel_type": "Diesel", "uom": "Litre", "seats": 15,
		}).insert(ignore_permissions=True).name

	def _roster(self, employee, availability, roster_type="Basic", on_date=None):
		"""One Employee Schedule row, written straight to the table: the controller's roster
		side effects are not what is under test."""
		on_date = on_date or self.date
		doc = frappe.new_doc("Employee Schedule")
		doc.update({
			"employee": employee, "date": on_date, "employee_availability": availability,
			"roster_type": roster_type,
		})
		doc.name = f"{on_date}_{employee}_{roster_type}"
		doc.db_insert()

	def _leave(self, employee, status="Approved", docstatus=1):
		doc = frappe.new_doc("Leave Application")
		doc.update({
			"employee": employee, "leave_type": "Annual Leave", "status": status,
			"from_date": add_days(self.date, -1), "to_date": add_days(self.date, 1),
		})
		doc.name = frappe.generate_hash(length=12)
		doc.docstatus = docstatus
		doc.db_insert()

	def _card(self, direction, start, end, pre_merge=None):
		"""A Transportation Shipment with only what the overnight rule reads."""
		doc = frappe.new_doc("Transportation Shipment")
		doc.update({
			"trip_direction": direction, "pre_merge_trip_direction": pre_merge,
			"start_time": start, "end_time": end, "status": "Assigned",
		})
		doc.name = "TS-OFFDUTY-" + frappe.generate_hash(length=6)
		doc.db_insert()
		return doc.name

	def _manifest(self, *employees, action="Boarding", shipment=None):
		doc = frappe.new_doc("Transportation Manifest")
		doc.vehicle_no = self.vehicle
		doc.schedule_date = self.date
		for employee in employees:
			doc.append("transportation_manifest_details", {
				"stop_name": "Off Duty Stop", "employee": employee, "employee_action": action,
				"scheduled_time": "06:00:00", "transportation_shipment": shipment,
			})
		doc.save()
		return doc

	def _row(self, doc, employee):
		return next(r for r in doc.transportation_manifest_details if r.employee == employee)

	# ── who is off duty ─────────────────────────────────────────────────────

	def test_day_off_and_client_day_off_read_as_day_off(self):
		self._roster(self.working, "Working")
		self._roster(self.day_off, "Day Off")
		self._roster(self._leaver(), "Client Day Off")
		statuses = off_duty_statuses(self.employees + [self._leaver()], self.date)
		self.assertEqual(statuses[self.working], "")
		self.assertEqual(statuses[self.day_off], OFF_DUTY_DAY_OFF)
		self.assertEqual(statuses[self._leaver()], OFF_DUTY_DAY_OFF)

	def test_overtime_on_a_day_off_still_travels(self):
		self._roster(self.day_off, "Day Off", "Basic")
		self._roster(self.day_off, "Working", "Over-Time")
		self.assertEqual(off_duty_statuses([self.day_off], self.date)[self.day_off], "")

	def test_other_availabilities_are_not_labelled(self):
		self._roster(self.day_off, "Client Event")
		self.assertEqual(off_duty_statuses([self.day_off], self.date)[self.day_off], "")

	def test_no_roster_row_is_not_labelled(self):
		self.assertEqual(off_duty_statuses([self.day_off], self.date)[self.day_off], "")

	def test_a_day_off_on_another_date_does_not_count(self):
		self._roster(self.day_off, "Day Off", on_date=add_days(self.date, 1))
		self._roster(self.day_off, "Working")
		self.assertEqual(off_duty_statuses([self.day_off], self.date)[self.day_off], "")

	def test_approved_leave_wins_over_a_surviving_working_row(self):
		self._roster(self._leaver(), "Working")
		self._leave(self._leaver())
		self.assertEqual(off_duty_statuses([self._leaver()], self.date)[self._leaver()], OFF_DUTY_LEAVE)

	def test_unapproved_leave_is_not_leave(self):
		self._roster(self._leaver(), "Working")
		self._leave(self._leaver(), status="Open", docstatus=0)
		self.assertEqual(off_duty_statuses([self._leaver()], self.date)[self._leaver()], "")

	# ── the manifest row ────────────────────────────────────────────────────

	def test_save_labels_rows_and_relabels_when_the_roster_changes(self):
		self._roster(self.working, "Working")
		self._roster(self.day_off, "Day Off")
		doc = self._manifest(self.working, self.day_off)
		self.assertFalse(self._row(doc, self.working).off_duty_status)
		self.assertEqual(self._row(doc, self.day_off).off_duty_status, OFF_DUTY_DAY_OFF)

		# Rostered back to work during the day: the label goes on the next save.
		frappe.db.set_value("Employee Schedule", f"{self.date}_{self.day_off}_Basic", "employee_availability", "Working")
		doc.reload()
		doc.save()
		self.assertFalse(self._row(doc, self.day_off).off_duty_status)

	def test_marking_an_off_duty_rider_is_refused(self):
		self._roster(self.day_off, "Day Off")
		doc = self._manifest(self.day_off)
		for status in ("Present", "Absent"):
			doc.reload()
			doc.transportation_manifest_details[0].attendance_status = status
			self.assertRaises(frappe.ValidationError, doc.save)

	def test_a_mark_made_before_the_label_appeared_does_not_block_saves(self):
		self._roster(self.day_off, "Working")
		doc = self._manifest(self.day_off)
		doc.transportation_manifest_details[0].attendance_status = "Present"
		doc.save()

		frappe.db.set_value("Employee Schedule", f"{self.date}_{self.day_off}_Basic", "employee_availability", "Day Off")
		doc.reload()
		doc.save()
		row = doc.transportation_manifest_details[0]
		self.assertEqual(row.off_duty_status, OFF_DUTY_DAY_OFF)
		self.assertEqual(row.attendance_status, "Present")

		# Clearing the old mark is always allowed.
		row.attendance_status = None
		doc.save()

	def test_bulk_present_skips_off_duty_riders(self):
		from one_fm.one_fm.api.doc_methods.transportation_manifest import mark_manifest_rows_present

		self._roster(self.working, "Working")
		self._roster(self.day_off, "Day Off")
		doc = self._manifest(self.working, self.day_off)
		result = mark_manifest_rows_present([r.name for r in doc.transportation_manifest_details])
		self.assertEqual([r["name"] for r in result["rows"]], [self._row(doc, self.working).name])
		doc.reload()
		self.assertEqual(self._row(doc, self.working).attendance_status, "Present")
		self.assertFalse(self._row(doc, self.day_off).attendance_status)

	def test_bulk_present_reads_the_roster_as_it_is_now(self):
		"""Labels stored at the last save can be stale: the button must still work."""
		from one_fm.one_fm.api.doc_methods.transportation_manifest import _apply_bulk_present

		self._roster(self.working, "Working")
		self._roster(self.day_off, "Working")
		doc = self._manifest(self.working, self.day_off)
		frappe.db.set_value("Employee Schedule", {"employee": self.day_off, "date": self.date},
			"employee_availability", "Day Off")
		result = _apply_bulk_present(doc.name, {r.name for r in doc.transportation_manifest_details})
		self.assertEqual([r["name"] for r in result["rows"]], [self._row(doc, self.working).name])
		doc.reload()
		self.assertEqual(self._row(doc, self.day_off).off_duty_status, OFF_DUTY_DAY_OFF)
		self.assertFalse(self._row(doc, self.day_off).attendance_status)

	def test_complete_stop_reads_the_roster_as_it_is_now(self):
		"""A rider who went on Day Off after the last save does not hold the stop open."""
		from one_fm.one_fm.doctype.transportation_manifest.manifest_sheet import (
			complete_stop,
			trigger_attendance_check,
		)

		self._roster(self.working, "Working")
		self._roster(self.day_off, "Working")
		doc = self._manifest(self.working, self.day_off)
		trigger_attendance_check(doc.name, 1)
		doc.reload()
		self._row(doc, self.working).attendance_status = "Present"
		doc.save()
		frappe.db.set_value("Employee Schedule", {"employee": self.day_off, "date": self.date},
			"employee_availability", "Day Off")
		self.assertEqual(complete_stop(doc.name, 1)["active_stop_sequence"], 2)

	def test_complete_stop_does_not_wait_for_off_duty_riders(self):
		from one_fm.one_fm.doctype.transportation_manifest.manifest_sheet import (
			complete_stop,
			trigger_attendance_check,
		)

		self._roster(self.working, "Working")
		self._roster(self.day_off, "Day Off")
		doc = self._manifest(self.working, self.day_off)
		trigger_attendance_check(doc.name, 1)
		doc.reload()
		self._row(doc, self.working).attendance_status = "Present"
		doc.save()
		self.assertEqual(complete_stop(doc.name, 1)["active_stop_sequence"], 2)

	def test_sheet_carries_the_label(self):
		from one_fm.one_fm.doctype.transportation_manifest.manifest_sheet import get_manifest_sheet

		self._roster(self.day_off, "Day Off")
		doc = self._manifest(self.day_off)
		passenger = get_manifest_sheet(doc.name)["stops"][0]["passengers"][0]
		self.assertEqual(passenger["off_duty_status"], OFF_DUTY_DAY_OFF)

	# ── counts ──────────────────────────────────────────────────────────────

	def test_slot_boarding_count_leaves_off_duty_riders_out(self):
		from one_fm.one_fm.doctype.transportation_manifest.manifest_board import group_slots

		rows = [
			frappe._dict(trip_time="06:00", trip_id="T1", trip_name="T1", vehicle_no="V1",
				manifest="M1", employee_action="Boarding", off_duty_status=status)
			for status in ("", OFF_DUTY_DAY_OFF, OFF_DUTY_LEAVE, None)
		]
		self.assertEqual(group_slots(rows)[0]["boarding"], 2)

	def test_a_rider_checked_in_before_the_label_appeared_still_counts(self):
		"""The driver's mark outranks a roster change made after it."""
		from one_fm.one_fm.doctype.transportation_manifest.manifest_board import _riding, group_slots

		row = frappe._dict(trip_time="06:00", trip_id="T1", trip_name="T1", vehicle_no="V1",
			manifest="M1", employee="E1", employee_action="Boarding", off_duty_status=OFF_DUTY_DAY_OFF,
			attendance_status="Present", qoa_status=None, reliever_employee=None)
		self.assertEqual(group_slots([row])[0]["boarding"], 1)
		self.assertEqual([r["row"].employee for r in _riding([row])], ["E1"])

	def test_lobby_board_leaves_off_duty_riders_out(self):
		from one_fm.one_fm.doctype.transportation_manifest.manifest_board import _riding

		rows = [
			frappe._dict(employee="E1", employee_action="Boarding", off_duty_status="",
				attendance_status=None, qoa_status=None, reliever_employee=None),
			frappe._dict(employee="E2", employee_action="Boarding", off_duty_status=OFF_DUTY_DAY_OFF,
				attendance_status=None, qoa_status=None, reliever_employee=None),
		]
		self.assertEqual([r["row"].employee for r in _riding(rows)], ["E1"])

	# ── the ride home from a night shift ────────────────────────────────────

	def test_crosses_midnight(self):
		self.assertTrue(_crosses_midnight("18:00:00", "06:00:00"))
		self.assertTrue(_crosses_midnight("21:00:00", "00:00:00"))
		self.assertFalse(_crosses_midnight("06:00:00", "18:00:00"))
		self.assertFalse(_crosses_midnight(None, "06:00:00"))

	def test_only_return_cards_of_a_night_shift_are_overnight(self):
		night_return = self._card("Return", "18:00:00", "06:00:00")
		merged_night_return = self._card("Mixed", "18:00:00", "06:00:00", pre_merge="Return")
		night_outward = self._card("Outward", "18:00:00", "06:00:00")
		merged_night_outward = self._card("Mixed", "18:00:00", "06:00:00", pre_merge="Outward")
		day_return = self._card("Return", "06:00:00", "18:00:00")
		self.assertEqual(
			overnight_return_cards({night_return, merged_night_return, night_outward, merged_night_outward, day_return}),
			{night_return, merged_night_return},
		)

	def test_a_shift_ending_at_midnight_is_overnight(self):
		"""00:00 comes back from the database as a zero, falsy timedelta: it is still a time."""
		card = self._card("Return", "21:00:00", "00:00:00")
		self.assertEqual(overnight_return_cards({card}), {card})

	def test_the_ride_home_after_a_night_shift_reads_last_nights_roster(self):
		"""Worked last night, off today: they ride home this morning, so no label."""
		self._roster(self.day_off, "Working", on_date=add_days(self.date, -1))
		self._roster(self.day_off, "Day Off")
		doc = self._manifest(self.day_off, shipment=self._card("Return", "18:00:00", "06:00:00"))
		self.assertFalse(doc.transportation_manifest_details[0].off_duty_status)

	def test_no_ride_home_when_last_night_was_a_day_off(self):
		"""Off last night, working tonight: nobody to bring home this morning."""
		self._roster(self.day_off, "Day Off", on_date=add_days(self.date, -1))
		self._roster(self.day_off, "Working")
		doc = self._manifest(self.day_off, shipment=self._card("Return", "18:00:00", "06:00:00"))
		self.assertEqual(doc.transportation_manifest_details[0].off_duty_status, OFF_DUTY_DAY_OFF)

	def test_the_ride_to_a_night_shift_reads_todays_roster(self):
		self._roster(self.day_off, "Working", on_date=add_days(self.date, -1))
		self._roster(self.day_off, "Day Off")
		doc = self._manifest(self.day_off, shipment=self._card("Outward", "18:00:00", "06:00:00"))
		self.assertEqual(doc.transportation_manifest_details[0].off_duty_status, OFF_DUTY_DAY_OFF)

	# ── opening the page ────────────────────────────────────────────────────

	def test_a_label_only_save_that_fails_does_not_break_the_page(self):
		"""Storing a refreshed label is best effort: the page opened before labels existed
		and must keep opening when a manifest cannot be saved right now."""
		from unittest.mock import patch

		from one_fm.one_fm.page.transportation_schedule.transportation_schedule import _save_labels_only

		self._roster(self.day_off, "Day Off")
		doc = self._manifest(self.day_off)
		messages = len(frappe.local.message_log or [])

		def refuse():
			frappe.throw(_("refused for the test"))

		with patch.object(doc, "save", side_effect=refuse):
			_save_labels_only(doc)
		self.assertEqual(len(frappe.local.message_log or []), messages)

	def test_a_deadlock_in_a_label_only_save_fails_the_request(self):
		"""A deadlock has already undone this request's earlier writes: carrying on would
		hand the page rows that no longer exist."""
		from unittest.mock import patch

		import pymysql
		from pymysql.constants import ER

		from one_fm.one_fm.page.transportation_schedule.transportation_schedule import _save_labels_only

		self._roster(self.day_off, "Day Off")
		doc = self._manifest(self.day_off)

		def deadlock():
			raise pymysql.err.OperationalError(ER.LOCK_DEADLOCK, "Deadlock found")

		with patch.object(doc, "save", side_effect=deadlock):
			self.assertRaises(pymysql.err.OperationalError, _save_labels_only, doc)

	def test_a_bare_error_in_a_label_only_save_does_not_break_the_page(self):
		from unittest.mock import patch

		from one_fm.one_fm.page.transportation_schedule.transportation_schedule import _save_labels_only

		self._roster(self.day_off, "Day Off")
		doc = self._manifest(self.day_off)
		with patch.object(doc, "save", side_effect=frappe.PermissionError()):
			_save_labels_only(doc)

	def test_complete_stop_still_accepts_a_numeric_trip_id(self):
		from frappe.utils.typing_validations import transform_parameter_types

		from one_fm.one_fm.doctype.transportation_manifest.manifest_sheet import complete_stop

		transform_parameter_types(complete_stop, (), {"manifest": "M1", "stop_sequence": 1, "trip_id": 801})
		transform_parameter_types(complete_stop, (), {"manifest": "M1", "stop_sequence": "1", "trip_id": "801"})
