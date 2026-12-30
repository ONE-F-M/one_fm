from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.transportation_manifest import manifest_day
from one_fm.one_fm.doctype.transportation_manifest.manifest_day import (
	compute_counters,
	compute_project_breakdown,
	compute_rail,
	compute_trip_rows,
)

MANGAF = "ACC-MANGAF"
MAHBOULA = "ACC-MAHBOULA"
LULU = "Lulu Fresh Market - Khairan"
LABELS = {MANGAF: "Mangaf 182", MAHBOULA: "Mahboula Camp"}


def _row(employee, camp=MANGAF, **kwargs):
	values = {
		"employee": employee,
		"employee_action": "Boarding",
		"trip_id": "S-401",
		"trip_name": "S-401",
		"trip_time": "04:00:00",
		"scheduled_time": "04:30:00",
		"stop_sequence": 4,
		"pickup_accommodation": camp,
		"attendance_status": None,
		"qoa_status": None,
		"project": LULU,
		"operations_site": "Lulu Khairan",
		"manifest": "MAN-1",
		"vehicle_no": "V-1",
	}
	values.update(kwargs)
	return frappe._dict(values)


def _rows():
	mangaf = [_row(f"E{i}", attendance_status="Present") for i in range(5)]
	mangaf += [_row(f"E{i}", trip_time="04:12:00", attendance_status="Absent") for i in range(5, 10)]
	mahboula = [
		_row("E0", camp=MAHBOULA, trip_id="S-402", trip_time="05:00:00", stop_sequence=1, qoa_status="Fail"),
		_row("E20", camp=MAHBOULA, trip_id="S-402", trip_time="05:00:00", stop_sequence=1, project="Other"),
	]
	return mangaf, mahboula


class TestCounters(FrappeTestCase):
	def test_a_camp_counts_only_its_own_rows(self):
		mangaf, mahboula = _rows()
		counters = compute_counters(mangaf, {})
		self.assertEqual(counters["boarding"], 10)
		self.assertEqual(counters["checked_in"], 5)
		self.assertEqual(counters["departures"], 2)
		self.assertEqual(counters["qoa_failed"], 0)
		self.assertEqual(compute_counters(mahboula, {})["qoa_failed"], 1)

	def test_a_camp_with_no_rows_is_all_zeros(self):
		self.assertEqual(set(compute_counters([], {}).values()), {0})

	def test_all_camps_sum_per_camp_except_staff_counted_once(self):
		mangaf, mahboula = _rows()
		combined = compute_counters(mangaf + mahboula, {})
		a, b = compute_counters(mangaf, {}), compute_counters(mahboula, {})
		for key in ("departures", "boarding", "checked_in", "qoa_failed", "stops_total"):
			self.assertEqual(combined[key], a[key] + b[key], key)
		self.assertEqual(a["staff"] + b["staff"], 12)
		self.assertEqual(combined["staff"], 11)

	def test_stops_locked_follow_the_run_pointer(self):
		mangaf, mahboula = _rows()
		rows = mangaf + mahboula
		self.assertEqual(compute_counters(rows, {})["stops_locked"], 0)
		counters = compute_counters(rows, {"MAN-1": {"S-401": 5, "S-402": 1}})
		self.assertEqual(counters["stops_total"], 2)
		self.assertEqual(counters["stops_locked"], 1)

	def test_departures_count_one_trip_running_twice_twice(self):
		mangaf, _mahboula = _rows()
		self.assertEqual(compute_counters(mangaf, {})["departures"], 2)
		self.assertEqual(compute_counters(mangaf[:5], {})["departures"], 1)


class TestBreakdown(FrappeTestCase):
	def test_projects_are_ordered_largest_first_with_share(self):
		mangaf, mahboula = _rows()
		result = compute_project_breakdown(mangaf + mahboula, LABELS)
		self.assertEqual(result["total_staff"], 11)
		self.assertEqual(result["project_count"], 2)
		first, second = result["projects"]
		self.assertEqual((first["project"], first["staff"]), (LULU, 10))
		self.assertEqual(first["share"], 90.9)
		self.assertEqual((first["sites"], first["departures"]), (1, 3))
		self.assertEqual(first["camps"], ["Mahboula Camp", "Mangaf 182"])
		self.assertEqual((second["project"], second["staff"]), ("Other", 1))

	def test_trip_rows_read_per_departure_and_stop_and_add_up(self):
		mangaf, _mahboula = _rows()
		rows = compute_trip_rows(mangaf, LABELS)
		self.assertEqual(len(rows), 2)
		self.assertEqual(
			[(r["trip_name"], r["departure_time"], r["staff"], r["stop_sequence"]) for r in rows],
			[("S-401", "04:00", 5, 4), ("S-401", "04:12", 5, 4)],
		)
		self.assertEqual(rows[0]["arrival_time"], "04:30")
		self.assertEqual(rows[0]["checked_in"], 5)
		self.assertEqual(rows[0]["camp_label"], "Mangaf 182")
		total = compute_project_breakdown(mangaf, LABELS)["projects"][0]["staff"]
		self.assertEqual(sum(r["staff"] for r in rows), total)

	def test_return_legs_do_not_double_count_onboarding(self):
		mangaf, _mahboula = _rows()
		rows = mangaf + [_row(f"E{i}", trip_id="S-401-R", trip_time="17:00:00", employee_action="Dropping Off") for i in range(10)]
		self.assertEqual(compute_project_breakdown(rows, LABELS)["projects"][0]["departures"], 2)
		self.assertEqual(sum(r["staff"] for r in compute_trip_rows(rows, LABELS)), 10)

	def test_rail_entries_name_their_camp(self):
		mangaf, mahboula = _rows()
		rail = compute_rail(mangaf + mahboula, LABELS)
		self.assertEqual(len(rail), 3)
		self.assertEqual({e["camp_label"] for e in rail}, {"Mangaf 182", "Mahboula Camp"})


class TestEndpoints(FrappeTestCase):
	def test_summary_follows_the_selected_camp_and_flags_an_empty_one(self):
		mangaf, mahboula = _rows()

		def scoped(accommodation, _date):
			return [r for r in mangaf + mahboula if not accommodation or r.pickup_accommodation == accommodation]

		with (
			patch.object(manifest_day, "_scope_rows", side_effect=scoped),
			patch.object(manifest_day, "_accommodation_labels", return_value=LABELS),
			patch.object(manifest_day, "_active_stop_maps", return_value={}),
		):
			camp = manifest_day.get_day_summary(accommodation=MANGAF)
			everything = manifest_day.get_day_summary()
			empty = manifest_day.get_day_summary(accommodation="ACC-NONE")

		self.assertEqual(camp["counters"]["boarding"], 10)
		self.assertFalse(camp["onboarding"]["show_camp_column"])
		self.assertEqual(everything["counters"]["boarding"], 12)
		self.assertTrue(everything["onboarding"]["show_camp_column"])
		self.assertEqual(len(everything["per_camp"]), 2)
		self.assertTrue(empty["is_empty"])
		self.assertEqual(set(empty["counters"].values()), {0})
