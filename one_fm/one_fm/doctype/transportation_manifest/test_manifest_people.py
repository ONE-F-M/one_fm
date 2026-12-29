from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.transportation_manifest import manifest_people


def _row(name, employee="EMP-1", scheduled_time="06:00:00", stop_sequence=2, **kwargs):
	return frappe._dict(
		name=name, employee=employee, employee_name="Eliza", scheduled_time=scheduled_time,
		stop_sequence=stop_sequence, trip_id="S-1", trip_time="05:00:00", manifest="TM-1",
		operations_shift="SHIFT-1", pickup_accommodation="ACC-1", **kwargs,
	)


class TestManifestPeople(FrappeTestCase):
	def test_legs_are_grouped_per_person_in_time_order(self):
		rows = [_row("late", scheduled_time="17:00:00"), _row("early"), _row("other", employee="EMP-2")]
		people = manifest_people.build_people(rows, {}, {}, {}, {})
		legs = {person["employee"]: [leg["row_id"] for leg in person["legs"]] for person in people}
		self.assertEqual(legs, {"EMP-1": ["early", "late"], "EMP-2": ["other"]})

	def test_leg_carries_supervisor_reliever_and_lock(self):
		boss = {"name": "Ataur", "role": "Shift Supervisor", "mobile": "965"}
		employees = {"EMP-9": {"employee_name": "Reliever", "cell_number": "111"}}
		leg = manifest_people.build_people(
			[_row("r1", reliever_employee="EMP-9")], employees, {"SHIFT-1": boss}, {}, {"TM-1": {"S-1": 3}}
		)[0]["legs"][0]
		self.assertEqual(leg["supervisor"], boss)
		self.assertEqual(leg["reliever"], {"name": "Reliever", "mobile": "111"})
		self.assertTrue(leg["locked"])

	def test_leg_without_supervisor_has_none(self):
		leg = manifest_people.build_people([_row("r1")], {}, {}, {}, {})[0]["legs"][0]
		self.assertIsNone(leg["supervisor"])

	def test_supervisor_falls_back_to_the_shift_field(self):
		boss = frappe._dict(name="EMP-S", employee_name="Ataur", cell_number="965", designation=None)
		with (
			patch.object(manifest_people, "get_shift_supervisor", return_value=None),
			patch.object(manifest_people.frappe.db, "get_value", return_value="EMP-S"),
			patch.object(manifest_people.frappe, "get_all", return_value=[boss]),
		):
			result = manifest_people._supervisors({"SHIFT-1"}, "2026-01-01")
		self.assertEqual(result["SHIFT-1"]["mobile"], "965")

	def test_reading_needs_manifest_permission(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			manifest_people.get_day_people()
