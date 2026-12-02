# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-005178: the Leave Ledger side of the nightly Annual Leave accrual, against a real database.

The accrual runs for every active allocation every night, so the ledger write has to be a rewrite
of one entry, not a cancel and an insert: the second shape adds a row per allocation per night.
These tests hit real Leave Ledger Entry rows on purpose. The sibling mock tests cover the batching
and the call shapes, and they cannot catch any of this.
"""

import erpnext
import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_months, flt, nowdate

from one_fm import utils
from one_fm.tests.utils import make_employee

LEAVE_TYPE = "_Test Paid Annual Leave WI005178"


class TestAnnualLeaveLedgerRewrite(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# Not get_test_employee(): it pins "_Test Company", which only exists on a clean test site
		cls.employee = make_employee("test_annual_leave_ledger@example.com", company=erpnext.get_default_company())
		if not frappe.db.exists("Leave Type", LEAVE_TYPE):
			leave_type = frappe.get_doc({
				"doctype": "Leave Type",
				"leave_type_name": LEAVE_TYPE,
				"one_fm_is_paid_annual_leave": 1,
				"is_carry_forward": 1,
				# Mandatory for a paid annual leave type, see utils.validate_leave_type_for_one_fm_paid_leave
				"leave_allocation_matrix": [{
					"leave_type": LEAVE_TYPE,
					"allocate_on_leave_application_status": "Approved",
				}],
			})
			# The matrix row points at the leave type being created, so the link cannot resolve yet
			leave_type.flags.ignore_links = True
			leave_type.insert(ignore_permissions=True)

	def setUp(self):
		self.clear_allocations()
		self.allocation = frappe.get_doc({
			"doctype": "Leave Allocation",
			"employee": self.employee.name,
			"employee_name": self.employee.employee_name,
			"leave_type": LEAVE_TYPE,
			"from_date": nowdate(),
			"to_date": add_months(nowdate(), 12),
			"new_leaves_allocated": 5,
		})
		self.allocation.insert(ignore_permissions=True)
		self.allocation.submit()

	def clear_allocations(self):
		"""Each test builds its own allocation for the same employee, and hrms refuses overlapping
		periods for one leave type, so clear what an earlier test left behind."""
		for name in frappe.get_all(
			"Leave Allocation",
			filters={"employee": self.employee.name, "leave_type": LEAVE_TYPE},
			pluck="name",
		):
			frappe.db.delete("Leave Ledger Entry", {"transaction_type": "Leave Allocation", "transaction_name": name})
			frappe.db.delete("Leave Allocation", {"name": name})

	def ledger_rows(self, docstatus=1):
		return frappe.get_all(
			"Leave Ledger Entry",
			filters={
				"transaction_type": "Leave Allocation",
				"transaction_name": self.allocation.name,
				"docstatus": docstatus,
			},
			fields=["name", "leaves", "is_carry_forward", "is_expired"],
			order_by="creation",
		)

	def add_ledger_row(self, leaves, is_carry_forward=0, is_expired=0):
		row = frappe.get_doc({
			"doctype": "Leave Ledger Entry",
			"employee": self.allocation.employee,
			"employee_name": self.allocation.employee_name,
			"leave_type": self.allocation.leave_type,
			"transaction_type": "Leave Allocation",
			"transaction_name": self.allocation.name,
			"leaves": leaves,
			"from_date": self.allocation.from_date,
			"to_date": self.allocation.to_date,
			"is_carry_forward": is_carry_forward,
			"is_expired": is_expired,
		})
		row.flags.ignore_permissions = True
		row.submit()
		return row.name

	def set_total(self, total):
		self.allocation.total_leaves_allocated = total
		frappe.db.set_value("Leave Allocation", self.allocation.name, "total_leaves_allocated", total)

	def test_the_accrual_entry_is_rewritten_in_place(self):
		before = self.ledger_rows()
		self.assertEqual(len(before), 1)

		self.set_total(7.5)
		utils.update_leave_ledger_for_paid_annual_leave(self.allocation)

		after = self.ledger_rows()
		self.assertEqual(len(after), 1)
		# Same row, new value. A cancel and insert would give a different name here.
		self.assertEqual(after[0].name, before[0].name)
		self.assertEqual(flt(after[0].leaves), 7.5)

	def test_a_year_of_nightly_runs_does_not_grow_the_ledger(self):
		# The regression this guards: cancel plus insert added one row per allocation per night,
		# about 1,882 rows a night on production.
		for day in range(1, 11):
			self.set_total(day)
			utils.update_leave_ledger_for_paid_annual_leave(self.allocation)

		self.assertEqual(len(self.ledger_rows()), 1)
		self.assertEqual(len(self.ledger_rows(docstatus=2)), 0)
		self.assertEqual(flt(self.ledger_rows()[0].leaves), 10)

	def test_the_whole_nightly_path_adds_no_rows_once_it_has_settled(self):
		"""Guards the regression the ledger-only tests cannot see.

		accrue_daily_leave_for_allocation used to save() the allocation. On a submitted document
		that runs the hrms on_update_after_submit, which inserts its own delta Leave Ledger Entry,
		so every night added a row that the rewrite below then cancelled, plus a Version row because
		Leave Allocation is tracked. Steady state has to be zero new rows of any kind.
		"""
		from unittest.mock import patch

		def versions():
			return frappe.db.count("Version", {"ref_doctype": "Leave Allocation", "docname": self.allocation.name})

		with patch.object(utils, "get_new_leave_allocated_for_annual_paid_leave", return_value=30 / 365):
			utils.accrue_daily_leave_for_allocation(self.allocation.name)
			settled = (len(self.ledger_rows()), len(self.ledger_rows(docstatus=2)), versions())

			for _ in range(5):
				utils.accrue_daily_leave_for_allocation(self.allocation.name)

		self.assertEqual((len(self.ledger_rows()), len(self.ledger_rows(docstatus=2)), versions()), settled)

		doc = frappe.get_doc("Leave Allocation", self.allocation.name)
		ledger_sum = sum(flt(r.leaves) for r in self.ledger_rows())
		self.assertAlmostEqual(ledger_sum, flt(doc.total_leaves_allocated), places=6)

	def test_duplicate_accrual_rows_are_collapsed_onto_one(self):
		# The shape the killed job left behind, e.g. HR-LAL-2026-01804
		keep = self.ledger_rows()[0].name
		extra = self.add_ledger_row(6.493)
		self.assertEqual(len(self.ledger_rows()), 2)

		self.set_total(7.068)
		utils.update_leave_ledger_for_paid_annual_leave(self.allocation)

		remaining = self.ledger_rows()
		self.assertEqual([d.name for d in remaining], [keep])
		self.assertEqual(flt(remaining[0].leaves), 7.068)
		# The duplicate is cancelled, never deleted, so the history stays readable
		self.assertEqual(frappe.db.get_value("Leave Ledger Entry", extra, "docstatus"), 2)

	def test_carry_forward_and_expiry_rows_are_left_alone(self):
		carried = self.add_ledger_row(4, is_carry_forward=1)
		expired = self.add_ledger_row(-4, is_expired=1)

		self.set_total(10)
		utils.update_leave_ledger_for_paid_annual_leave(self.allocation)

		self.assertEqual(frappe.db.get_value("Leave Ledger Entry", carried, "docstatus"), 1)
		self.assertEqual(frappe.db.get_value("Leave Ledger Entry", expired, "docstatus"), 1)
		accrual = [d for d in self.ledger_rows() if not d.is_carry_forward and not d.is_expired]
		self.assertEqual(len(accrual), 1)
		# The accrual carries the total less what the carry forward row already holds
		self.assertEqual(flt(accrual[0].leaves), 6)

	def test_it_refuses_to_write_a_negative_accrual_entry(self):
		"""The HR-LAL-2022-01491 shape, which is how the first ledger repair drove records negative.

		A carry forward row of +76.947 left standing against a document total of 0 after the leave
		expired, plus the -76.947 expiry reversal. Taking total minus carry forward gives an accrual
		of -76.947 and a ledger that sums to -76.947. No live allocation is in this state, but the
		writer must refuse rather than write the difference, and it must raise rather than return:
		the caller has already written the allocation by then, so returning quietly would commit a
		document whose ledger was never rewritten, which is the drift this job exists to stop.
		"""
		for row in self.ledger_rows():
			frappe.db.set_value("Leave Ledger Entry", row.name, "docstatus", 2)
		carried = self.add_ledger_row(76.947, is_carry_forward=1)
		expired = self.add_ledger_row(-76.947, is_expired=1)
		self.set_total(0)
		frappe.db.set_value("Leave Allocation", self.allocation.name, "unused_leaves", 0)

		before = {r.name: flt(r.leaves) for r in self.ledger_rows()}
		with self.assertRaises(frappe.ValidationError):
			utils.update_leave_ledger_for_paid_annual_leave(self.allocation)

		# Nothing written, nothing cancelled, no negative entry created
		self.assertEqual({r.name: flt(r.leaves) for r in self.ledger_rows()}, before)
		self.assertEqual(frappe.db.get_value("Leave Ledger Entry", carried, "docstatus"), 1)
		self.assertEqual(frappe.db.get_value("Leave Ledger Entry", expired, "docstatus"), 1)
		self.assertFalse([r for r in self.ledger_rows() if flt(r.leaves) < 0 and not r.is_expired])

	def test_the_batch_rolls_the_allocation_back_when_the_ledger_is_refused(self):
		"""The property the raise buys: document and ledger move together or not at all."""
		for row in self.ledger_rows():
			frappe.db.set_value("Leave Ledger Entry", row.name, "docstatus", 2)
		self.add_ledger_row(76.947, is_carry_forward=1)
		frappe.db.set_value("Leave Allocation", self.allocation.name, {"unused_leaves": 0, "new_leaves_allocated": 0})

		doc_before = frappe.db.get_value(
			"Leave Allocation", self.allocation.name, ["new_leaves_allocated", "total_leaves_allocated"], as_dict=True
		)
		ledger_before = {r.name: flt(r.leaves) for r in self.ledger_rows()}

		from unittest.mock import patch
		with patch.object(utils, "get_new_leave_allocated_for_annual_paid_leave", return_value=30 / 365):
			utils.increase_daily_leave_balance_for_batch([self.allocation.name])

		doc_after = frappe.db.get_value(
			"Leave Allocation", self.allocation.name, ["new_leaves_allocated", "total_leaves_allocated"], as_dict=True
		)
		self.assertEqual(doc_after, doc_before)
		self.assertEqual({r.name: flt(r.leaves) for r in self.ledger_rows()}, ledger_before)


class TestEarnedAnnualLeaveFormula(FrappeTestCase):
	def test_it_counts_the_first_day_and_stops_at_the_period_end(self):
		allocation = frappe._dict(
			employee="EMP-1",
			leave_type=LEAVE_TYPE,
			from_date="2026-07-01",
			to_date="2026-07-10",
		)
		leave_type = frappe._dict(one_fm_is_paid_annual_leave=1, one_fm_annual_leave_allocation_reduction=None)

		from unittest.mock import patch
		with patch.object(utils, "get_new_leave_allocated_for_annual_paid_leave", return_value=1.0):
			# from_date itself earns, so one day in is two days of accrual
			self.assertEqual(utils.get_earned_annual_leave(allocation, leave_type, "2026-07-02"), 2.0)
			# capped at to_date, a closed allocation does not keep earning
			self.assertEqual(utils.get_earned_annual_leave(allocation, leave_type, "2026-12-31"), 10.0)
			# before the period starts there is nothing to earn
			self.assertIsNone(utils.get_earned_annual_leave(allocation, leave_type, "2026-06-30"))

	def test_it_refuses_a_leave_type_that_does_not_earn_annual_leave(self):
		"""The daily rate is company wide and ignores the leave type, so without this guard the
		whitelisted recalculate endpoint would earn Annual Leave onto, say, a Sick Leave allocation
		and rewrite that ledger. The form button is limited to Annual Leave, the endpoint was not."""
		allocation = frappe._dict(
			employee="EMP-1",
			leave_type="Sick Leave",
			from_date="2026-07-01",
			to_date="2026-07-10",
		)
		sick = frappe._dict(one_fm_is_paid_annual_leave=0, one_fm_annual_leave_allocation_reduction=None)

		from unittest.mock import patch
		with patch.object(utils, "get_new_leave_allocated_for_annual_paid_leave", return_value=1.0) as rate:
			self.assertIsNone(utils.get_earned_annual_leave(allocation, sick, "2026-07-05"))
		rate.assert_not_called()
