# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""A reliever takes the absent employee's seat on the absent employee's card (WI-004957).

The overlay says who covers whom (``covers = {reliever: covered}``); the demand builder
then files the reliever under the COVERED person's accommodation, so the swap happens on
the existing card instead of making a second one for the reliever's own camp.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.page.transportation_schedule import traceability_matrix as matrix
from one_fm.one_fm.page.transportation_schedule import transportation_schedule as ts
from one_fm.tests.test_shipment_generation_report import _checkin, _tables

LABELS = {"ACC-1": "Camp One", "ACC-2": "Camp Two"}
EMPLOYEES = {"ABSENT": "S1", "STAYS": "S1", "RELIEVER": "S1"}


def _overlay(covers_map, shift_map):
	"""An apply_to_shift_map stand-in: reports the covers and returns the swapped map."""

	def apply(emp_shift_map, on_date=None, covers=None):
		if covers is not None:
			covers.update(covers_map)
		return dict(shift_map)

	return apply


class TestRelieverTakesTheCoveredSeat(FrappeTestCase):
	def _grouped(self, checkins, covers_map, shift_map, asked=None):
		get_all = _tables(["S1"], EMPLOYEES, LABELS, ["ACC-1", "ACC-2"])

		def latest(ids):
			if asked is not None:
				asked.extend(ids)
			return {e: checkins[e] for e in ids if e in checkins}

		with patch.object(ts.frappe, "get_all", side_effect=get_all), \
				patch.object(ts, "apply_to_shift_map", side_effect=_overlay(covers_map, shift_map)), \
				patch.object(matrix, "_latest_checkins", side_effect=latest):
			return ts.get_grouped_employees_by_accommodation()

	def test_a_cross_camp_reliever_is_filed_on_the_covered_persons_card(self):
		# AC1: RELIEVER sleeps in Camp Two but rides ABSENT's seat out of Camp One.
		checkins = {
			"ABSENT": _checkin("ABSENT", "ACC-1"),
			"STAYS": _checkin("STAYS", "ACC-1"),
			"RELIEVER": _checkin("RELIEVER", "ACC-2"),
		}

		nested = self._grouped(
			checkins, {"RELIEVER": "ABSENT"}, {"STAYS": "S1", "RELIEVER": "S1"}
		)

		self.assertEqual(list(nested), ["ACC-1"])
		self.assertEqual(sorted(nested["ACC-1"]["shifts"]["S1"]), ["RELIEVER", "STAYS"])

	def test_the_headcount_does_not_change(self):
		# AC3: one reliever for one absent employee, same number of seats.
		checkins = {
			"ABSENT": _checkin("ABSENT", "ACC-1"),
			"STAYS": _checkin("STAYS", "ACC-1"),
			"RELIEVER": _checkin("RELIEVER", "ACC-2"),
		}

		nested = self._grouped(
			checkins, {"RELIEVER": "ABSENT"}, {"STAYS": "S1", "RELIEVER": "S1"}
		)

		self.assertEqual(len(nested["ACC-1"]["shifts"]["S1"]), 2)

	def test_the_covered_persons_check_in_is_read_too(self):
		# ABSENT is not in the post-overlay map, so it must be asked for explicitly.
		asked = []
		checkins = {"STAYS": _checkin("STAYS", "ACC-1"), "ABSENT": _checkin("ABSENT", "ACC-1")}

		self._grouped(
			checkins, {"RELIEVER": "ABSENT"}, {"STAYS": "S1", "RELIEVER": "S1"}, asked=asked
		)

		self.assertIn("ABSENT", asked)

	def test_the_covered_persons_row_is_copied_not_changed(self):
		checkins = {
			"ABSENT": _checkin("ABSENT", "ACC-1"),
			"STAYS": _checkin("STAYS", "ACC-1"),
			"RELIEVER": _checkin("RELIEVER", "ACC-2"),
		}

		self._grouped(checkins, {"RELIEVER": "ABSENT"}, {"STAYS": "S1", "RELIEVER": "S1"})

		self.assertEqual(checkins["ABSENT"].employee, "ABSENT")
		self.assertEqual(checkins["RELIEVER"].accommodation, "ACC-2")

	def test_a_covered_person_who_left_the_camp_falls_back_to_the_relievers_own_row(self):
		checkins = {
			"ABSENT": _checkin("ABSENT", "ACC-1", checked_out=1),
			"STAYS": _checkin("STAYS", "ACC-1"),
			"RELIEVER": _checkin("RELIEVER", "ACC-2"),
		}

		nested = self._grouped(
			checkins, {"RELIEVER": "ABSENT"}, {"STAYS": "S1", "RELIEVER": "S1"}
		)

		self.assertEqual(nested["ACC-1"]["shifts"]["S1"], ["STAYS"])
		self.assertEqual(nested["ACC-2"]["shifts"]["S1"], ["RELIEVER"])

	def test_two_absences_on_one_card_each_get_their_own_reliever(self):
		# AC7: each reliever takes the seat of the person they cover.
		checkins = {
			"ABSENT": _checkin("ABSENT", "ACC-1"),
			"STAYS": _checkin("STAYS", "ACC-1"),
			"RELIEVER": _checkin("RELIEVER", "ACC-2"),
			"RELIEVER2": _checkin("RELIEVER2", "ACC-2"),
		}

		nested = self._grouped(
			checkins,
			{"RELIEVER": "ABSENT", "RELIEVER2": "STAYS"},
			{"RELIEVER": "S1", "RELIEVER2": "S1"},
		)

		self.assertEqual(list(nested), ["ACC-1"])
		self.assertEqual(sorted(nested["ACC-1"]["shifts"]["S1"]), ["RELIEVER", "RELIEVER2"])

	def test_no_covers_leaves_everyone_on_their_own_card(self):
		checkins = {
			"STAYS": _checkin("STAYS", "ACC-1"),
			"RELIEVER": _checkin("RELIEVER", "ACC-2"),
		}

		nested = self._grouped(checkins, {}, {"STAYS": "S1", "RELIEVER": "S1"})

		self.assertEqual(nested["ACC-1"]["shifts"]["S1"], ["STAYS"])
		self.assertEqual(nested["ACC-2"]["shifts"]["S1"], ["RELIEVER"])
