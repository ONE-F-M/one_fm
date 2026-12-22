# Copyright (c) 2020, ONE FM and Contributors
# See license.txt
"""Occurrence numbering of penalties (WI-006109, HD 1993616).

A penalty's occurrence number is its place among the employee's penalties of the same type in
date order, whatever order they are entered in. It sets the levy and the deduction days from the
active penalty matrix.
"""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, add_to_date, getdate, nowdate

from one_fm.legal.doctype.penalty_deduction_schedules.penalty_deduction_schedules import (
	sync_penalty_ledger_row,
)

BASE = getdate("2026-11-02")

# Days for occurrences 1 to 6, the shape of the live matrix: a verbal warning, then deductions, then Termination.
LEVIED = ["Verbal", "Deduction", "Deduction", "Deduction", "Deduction", "Termination"]
DAYS = [0, 1, 2, 3, 4, 0]


class PenaltyTestCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# The site must have what production has: the Penalty process app, the workflow_state
		# column it maintains on Penalty, and two employees to issue between.
		if "processa" not in frappe.get_installed_apps():
			raise unittest.SkipTest("Needs the processa app")
		if not frappe.db.has_column("Penalty", "workflow_state"):
			raise unittest.SkipTest("Needs the workflow_state field on Penalty")
		employees = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name", limit=2)
		if len(employees) < 2:
			raise unittest.SkipTest("Needs two active Employees")
		cls.recipient, cls.issuer = employees
		cls.penalty_list = frappe.db.get_value("Penalty List", {"active": 1})
		if not cls.penalty_list:
			cls.penalty_list = frappe.get_doc({"doctype": "Penalty List", "active": 1}).insert(ignore_permissions=True).name

	def setUp(self):
		# The Processa maps run on document events and can commit; keep them out of these tests.
		for target in (
			"processa.processa_engine.triggers.on_doc_event",
			"processa.processa_engine.triggers.guard_bpmn_document",
			"frappe.enqueue",
		):
			patcher = patch(target)
			patcher.start()
			self.addCleanup(patcher.stop)
		frappe.db.savepoint("test_penalty_occurrence")
		self.addCleanup(frappe.db.rollback, save_point="test_penalty_occurrence")
		self.penalty_type = self.make_penalty_type()

	def make_penalty_type(self):
		name = f"_Test WI-006109 {frappe.generate_hash(length=8)}"
		frappe.get_doc({"doctype": "Penalty Type", "penalty_name": name}).insert(ignore_permissions=True)
		row = {"doctype": "Penalty Details", "name": frappe.generate_hash(length=10), "parent": self.penalty_list,
			"parenttype": "Penalty List", "parentfield": "penalty_details", "idx": 9999,
			"penalty_description_english": name}
		for i in range(6):
			row[f"occurence_type{i + 1}"] = LEVIED[i]
			row[f"occurence{i + 1}"] = DAYS[i]
		frappe.get_doc(row).db_insert()
		self.matrix_row = row["name"]
		return name

	def make_penalty(self, date, workflow_state="Penalty Issued", issuer=None, **kw):
		penalty = frappe.new_doc("Penalty")
		penalty.update({
			"recipient_employee": self.recipient,
			"issuer_employee": issuer or self.issuer,
			"penalty_issuance_time": f"{date} 00:00:00",
			"workflow_state": workflow_state,
			**kw,
		})
		penalty.append("penalty_details", {"penalty_type": self.penalty_type})
		return penalty.insert(ignore_permissions=True)

	def numbering(self, penalty):
		"""(occurrence, period start, levied, days) as saved for the penalty's row."""
		row = frappe.db.get_value(
			"Penalty Issuance Details",
			{"parenttype": "Penalty", "parent": penalty.name},
			["occurence_number", "period_start_date", "penalty_levied", "deduction"],
			as_dict=True,
		)
		return (row.occurence_number, getdate(row.period_start_date) if row.period_start_date else None,
			row.penalty_levied, row.deduction)


class TestOccurrenceNumbering(PenaltyTestCase):
	def test_penalties_in_date_order_number_one_two_three(self):
		penalties = [self.make_penalty(add_days(BASE, i)) for i in range(3)]
		self.assertEqual([self.numbering(p) for p in penalties], [
			(1, BASE, "Verbal", 0),
			(2, BASE, "Deduction", 1),
			(3, BASE, "Deduction", 2),
		])
		row = penalties[0].penalty_details[0]
		self.assertEqual(getdate(row.period_lapse_date), getdate(add_to_date(BASE, years=1)))

	def test_a_back_dated_penalty_between_two_moves_the_later_one_up(self):
		first = self.make_penalty(BASE)
		third = self.make_penalty(add_days(BASE, 2))
		second = self.make_penalty(add_days(BASE, 1))
		self.assertEqual(self.numbering(first), (1, BASE, "Verbal", 0))
		self.assertEqual(self.numbering(second), (2, BASE, "Deduction", 1))
		self.assertEqual(self.numbering(third), (3, BASE, "Deduction", 2))

	def test_a_back_dated_penalty_before_the_first_starts_the_period(self):
		later = [self.make_penalty(add_days(BASE, i)) for i in (3, 4)]
		earliest = self.make_penalty(BASE)
		self.assertEqual(self.numbering(earliest), (1, BASE, "Verbal", 0))
		self.assertEqual([self.numbering(p) for p in later], [
			(2, BASE, "Deduction", 1),
			(3, BASE, "Deduction", 2),
		])

	def test_the_example_from_the_ticket(self):
		# HD 1993616: absences on five days, entered 10th, 11th, 12th, then 8th, 9th.
		days = [add_days(BASE, i) for i in range(5)]
		penalties = {d: None for d in days}
		for d in days[2:] + days[:2]:
			penalties[d] = self.make_penalty(d)
		self.assertEqual([self.numbering(penalties[d])[0] for d in days], [1, 2, 3, 4, 5])
		self.assertEqual(sum(self.numbering(penalties[d])[3] for d in days), 10)

	def test_a_penalty_after_the_period_lapses_starts_again_at_one(self):
		self.make_penalty(BASE)
		after = add_days(add_to_date(BASE, years=1), 1)
		later = self.make_penalty(after)
		self.assertEqual(self.numbering(later), (1, getdate(after), "Verbal", 0))

	def test_the_sixth_and_later_occurrences_take_the_termination_column(self):
		penalties = [self.make_penalty(add_days(BASE, i)) for i in range(7)]
		self.assertEqual(self.numbering(penalties[5]), (6, BASE, "Termination", 0))
		self.assertEqual(self.numbering(penalties[6]), (7, BASE, "Termination", 0))

	def test_a_rejected_penalty_is_not_counted(self):
		self.make_penalty(BASE, workflow_state="Penalty Rejected")
		self.assertEqual(self.numbering(self.make_penalty(add_days(BASE, 1)))[0], 1)

	def test_an_older_penalty_without_a_period_is_counted_and_left_as_it_is(self):
		legacy = self.make_penalty(add_days(BASE, -30), workflow_state="Penalty Accepted", deduction_not_applicable=1)
		frappe.db.set_value(
			"Penalty Issuance Details",
			legacy.penalty_details[0].name,
			{"occurence_number": 0, "period_start_date": None, "period_lapse_date": None, "penalty_levied": None, "deduction": 0},
		)
		self.assertEqual(self.numbering(self.make_penalty(BASE))[0], 2)
		self.assertEqual(self.numbering(legacy), (0, None, None, 0))

	def test_a_deducted_penalty_keeps_its_number_and_still_counts(self):
		deducted = self.make_penalty(add_days(BASE, 1))
		frappe.db.set_value("Penalty", deducted.name, "penalty_deduction", "LGL-PD-TEST", update_modified=False)
		later = self.make_penalty(add_days(BASE, 2))
		self.make_penalty(BASE)
		self.assertEqual(self.numbering(deducted), (1, getdate(add_days(BASE, 1)), "Verbal", 0))
		self.assertEqual(self.numbering(later)[0], 3)

	def test_a_penalty_that_fails_validation_renumbers_nothing(self):
		later = self.make_penalty(add_days(BASE, 1))
		with self.assertRaises(frappe.ValidationError):
			self.make_penalty(BASE, issuer=self.recipient)
		self.assertEqual(self.numbering(later), (1, getdate(add_days(BASE, 1)), "Verbal", 0))


class TestRenumberingNeverBlocksAPenalty(PenaltyTestCase):
	def test_a_penalty_without_any_date_is_not_counted(self):
		undated = self.make_penalty(BASE)
		frappe.db.set_value("Penalty", undated.name, {"penalty_issuance_time": None, "penalty_occurence_time": None})
		# Counted as "today" it would sit before a penalty dated after today; it must not count at all.
		self.assertEqual(self.numbering(self.make_penalty(add_days(nowdate(), 30)))[0], 1)

	def test_a_failure_while_renumbering_still_saves_the_penalty_and_undoes_the_renumbering(self):
		later = self.make_penalty(add_days(BASE, 1))
		with patch("one_fm.legal.doctype.penalty.penalty.sync_ledger", side_effect=Exception("ledger down")), \
			patch("frappe.log_error") as log_error:
			earlier = self.make_penalty(BASE)
		self.assertTrue(frappe.db.exists("Penalty", earlier.name))
		self.assertEqual(self.numbering(earlier)[0], 1)
		# The renumbering written before the failure is rolled back, not left half done.
		self.assertEqual(self.numbering(later), (1, getdate(add_days(BASE, 1)), "Verbal", 0))
		log_error.assert_called_once()

	def test_a_penalty_without_a_recipient_renumbers_nothing(self):
		with patch("one_fm.legal.doctype.penalty.penalty.renumber_occurrences") as renumber:
			self.make_penalty(BASE, recipient_employee=None)
		renumber.assert_not_called()


class TestWhatRenumberingLeavesAlone(PenaltyTestCase):
	def test_a_penalty_created_before_october_is_counted_but_not_rewritten(self):
		old = self.make_penalty(add_days(BASE, 1))
		frappe.db.set_value("Penalty", old.name, "creation", "2026-09-15 10:00:00", update_modified=False)
		frappe.db.set_value("Penalty Issuance Details", old.penalty_details[0].name, "deduction", 7)
		earliest = self.make_penalty(BASE)
		self.assertEqual(self.numbering(earliest)[0], 1)
		self.assertEqual(self.numbering(old), (1, getdate(add_days(BASE, 1)), "Verbal", 7))
		self.assertEqual(self.numbering(self.make_penalty(add_days(BASE, 2)))[0], 3)

	def test_a_type_missing_from_the_matrix_keeps_its_days(self):
		later = self.make_penalty(add_days(BASE, 2))
		frappe.db.delete("Penalty Details", {"name": self.matrix_row})
		self.make_penalty(BASE)
		self.assertEqual(self.numbering(later), (1, getdate(add_days(BASE, 2)), "Verbal", 0))

	def test_an_insert_that_fails_after_validation_renumbers_nothing(self):
		later = self.make_penalty(add_days(BASE, 1))
		with patch(
			"one_fm.legal.doctype.penalty.penalty.Penalty.db_insert", side_effect=frappe.DuplicateEntryError
		), self.assertRaises(frappe.DuplicateEntryError):
			self.make_penalty(BASE)
		self.assertEqual(self.numbering(later), (1, getdate(add_days(BASE, 1)), "Verbal", 0))


class TestLedgerFollowsTheDays(PenaltyTestCase):
	def ledger_days(self, penalty):
		return frappe.db.get_value(
			"Penalty Deduction Details",
			{"parenttype": "Penalty Deduction Schedules", "penalty": penalty.name},
			"deduction_days",
		)

	def test_a_renumbered_penalty_gets_a_ledger_row_once_it_has_days(self):
		later = self.make_penalty(add_days(BASE, 1))
		self.assertIsNone(self.ledger_days(later))  # a verbal warning has nothing to deduct
		self.make_penalty(BASE)
		self.assertEqual(self.ledger_days(later), 1)

	def test_an_existing_ledger_row_takes_the_new_days(self):
		self.make_penalty(BASE)
		later = self.make_penalty(add_days(BASE, 2))
		sync_penalty_ledger_row(later.name)  # what the Penalty process does on insert
		self.assertEqual(self.ledger_days(later), 1)
		self.make_penalty(add_days(BASE, 1))
		self.assertEqual(self.ledger_days(later), 2)
		rows = frappe.db.count("Penalty Deduction Details", {"parenttype": "Penalty Deduction Schedules", "penalty": later.name})
		self.assertEqual(rows, 1)

	def test_the_ledger_totals_are_recalculated(self):
		self.make_penalty(BASE)
		self.make_penalty(add_days(BASE, 2))
		self.make_penalty(add_days(BASE, 1))
		schedule = frappe.db.get_value("Penalty Deduction Schedules", {"employee": self.recipient})
		total = frappe.db.get_value("Penalty Deduction Schedules", schedule, "total_deduction_days")
		rows = frappe.get_all(
			"Penalty Deduction Details",
			filters={"parenttype": "Penalty Deduction Schedules", "parent": schedule},
			pluck="deduction_days",
		)
		self.assertEqual(total, sum(rows))


class TestRenumberPatch(PenaltyTestCase):
	def test_the_patch_fixes_wrong_numbers_and_a_second_run_changes_nothing(self):
		from one_fm.patches.v15_0 import renumber_back_dated_penalty_occurrences as renumber_patch

		penalties = [self.make_penalty(add_days(BASE, i)) for i in range(3)]
		# The old numbering: entered out of order, each restarted at 1.
		for penalty in penalties:
			frappe.db.set_value(
				"Penalty Issuance Details",
				penalty.penalty_details[0].name,
				{"occurence_number": 1, "penalty_levied": "Verbal", "deduction": 0},
			)

		with patch("builtins.print"):
			renumber_patch.execute()
		after_first = [self.numbering(p) for p in penalties]
		self.assertEqual([n[0] for n in after_first], [1, 2, 3])
		self.assertEqual([n[3] for n in after_first], [0, 1, 2])

		with patch("builtins.print"):
			renumber_patch.execute()
		self.assertEqual([self.numbering(p) for p in penalties], after_first)
