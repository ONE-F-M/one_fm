# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-005178: the nightly Annual Leave accrual is a dispatcher of batches, each allocation is atomic,
and the recalculate button updates the document and the ledger together (and checks permission).

These tests mock the database layer, so they do not depend on Leave Allocation fixtures."""

from unittest.mock import MagicMock, call, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm import utils
from one_fm.overrides import leave_allocation as leave_allocation_override


class TestAccrualDispatcher(FrappeTestCase):
	def test_list_is_split_into_batches_on_the_long_queue(self):
		names = [frappe._dict(name=f"HR-LAL-{i:04d}", leave_type="Annual Leave") for i in range(250)]
		with patch.object(utils, "get_paid_annual_leave_allocation_list", return_value=names), \
			patch.object(utils.frappe, "enqueue") as enqueue:
			utils.increase_daily_leave_balance()

		self.assertEqual(enqueue.call_count, 3)
		sizes = [len(c.kwargs["allocation_names"]) for c in enqueue.call_args_list]
		self.assertEqual(sizes, [100, 100, 50])
		for c in enqueue.call_args_list:
			self.assertEqual(c.args[0], "one_fm.utils.increase_daily_leave_balance_for_batch")
			self.assertEqual(c.kwargs["queue"], "long")
			self.assertEqual(c.kwargs["timeout"], utils.LEAVE_ACCRUAL_BATCH_TIMEOUT)
		flat = [n for c in enqueue.call_args_list for n in c.kwargs["allocation_names"]]
		self.assertEqual(flat, [d.name for d in names])

	def test_dispatcher_does_no_accrual_itself(self):
		with patch.object(utils, "get_paid_annual_leave_allocation_list", return_value=[frappe._dict(name="A", leave_type="x")]), \
			patch.object(utils.frappe, "enqueue"), \
			patch.object(utils, "accrue_daily_leave_for_allocation") as accrue:
			utils.increase_daily_leave_balance()
		accrue.assert_not_called()

	def test_list_failure_is_logged_without_name_error(self):
		with patch.object(utils, "get_paid_annual_leave_allocation_list", side_effect=RuntimeError("boom")), \
			patch.object(utils.frappe, "enqueue") as enqueue, \
			patch.object(utils.frappe, "log_error") as log_error:
			utils.increase_daily_leave_balance()
		enqueue.assert_not_called()
		log_error.assert_called_once()
		self.assertIn("boom", log_error.call_args.kwargs["message"])


class TestAtomicBatch(FrappeTestCase):
	def test_commit_once_per_batch_and_failed_allocation_rolls_back_alone(self):
		def accrue(name, leave_types):
			if name == "BAD":
				raise RuntimeError("ledger failed")

		db = MagicMock()
		with patch.object(utils, "accrue_daily_leave_for_allocation", side_effect=accrue) as accrue_mock, \
			patch.object(utils.frappe, "db", db), \
			patch.object(utils.frappe, "log_error") as log_error:
			utils.increase_daily_leave_balance_for_batch(["A", "BAD", "C"])

		self.assertEqual(accrue_mock.call_count, 3)
		self.assertEqual(db.savepoint.call_count, 3)
		db.rollback.assert_called_once()
		self.assertIn("save_point", db.rollback.call_args.kwargs)
		self.assertEqual(db.release_savepoint.call_count, 2)
		log_error.assert_called_once()
		# one commit for the whole batch, and it is the last database call
		db.commit.assert_called_once()
		self.assertEqual(db.method_calls[-1], call.commit())

	def test_accrual_validates_then_writes_the_fields_and_the_ledger_without_a_document_save(self):
		order = []
		allocation = MagicMock(from_date="2026-07-01", to_date="2027-06-30", new_leaves_allocated=0, unused_leaves=0)
		allocation.leave_type = "Annual Leave"
		allocation.validate_leave_days_and_dates.side_effect = lambda: order.append("validate")
		leave_type = MagicMock()

		def fake_get_doc(doctype, name):
			return allocation if doctype == "Leave Allocation" else leave_type

		with patch.object(utils.frappe, "get_doc", side_effect=fake_get_doc), \
			patch.object(utils, "get_new_leave_allocated_for_annual_paid_leave", return_value=0.082), \
			patch.object(utils, "nowdate", return_value="2026-07-11"), \
			patch.object(utils.frappe.db, "set_value", side_effect=lambda *a, **kw: order.append("set_value")), \
			patch.object(utils, "update_leave_ledger_for_paid_annual_leave",
				side_effect=lambda a: order.append("ledger")) as ledger, \
			patch.object(utils.frappe.db, "commit") as commit:
			changed = utils.accrue_daily_leave_for_allocation("HR-LAL-1")

		self.assertTrue(changed)
		self.assertEqual(order, ["validate", "set_value", "ledger"])
		# save() on a submitted allocation runs the hrms on_update_after_submit, which inserts a
		# second ledger entry and a Version row every night. The guards it would have run are kept.
		allocation.save.assert_not_called()
		allocation.submit.assert_not_called()
		ledger.assert_called_once_with(allocation)
		commit.assert_not_called()
		self.assertAlmostEqual(allocation.new_leaves_allocated, 10 * 0.082 + 0.082)
		self.assertEqual(allocation.total_leaves_allocated, allocation.new_leaves_allocated)

	def test_the_rewrite_uses_no_raw_sql(self):
		allocation = MagicMock(total_leaves_allocated=10.0, from_date="2026-07-01", to_date="2027-06-30")
		allocation.name = "HR-LAL-1"
		with patch.object(utils.frappe.db, "get_value", return_value=2.0), \
			patch.object(utils.frappe.db, "sql") as raw_sql, \
			patch.object(utils, "set_annual_leave_accrual_ledger_entry") as set_entry:
			utils.update_leave_ledger_for_paid_annual_leave(allocation)

		raw_sql.assert_not_called()
		# carry forward rows (2.0) are kept, the accrual entry carries the rest of the document total
		set_entry.assert_called_once_with(allocation, 8.0)


class TestRecalculateEndpoint(FrappeTestCase):
	def _allocation(self, **overrides):
		values = dict(
			docstatus=1, employee="HR-EMP-1", from_date="2026-07-01", leave_policy_assignment="LPA-1",
			new_leaves_allocated=7.068, total_leaves_allocated=7.068, unused_leaves=0,
		)
		values.update(overrides)
		allocation = MagicMock(**values)
		allocation.name = "HR-LAL-1"
		return allocation

	def test_user_without_write_permission_is_refused(self):
		with patch.object(leave_allocation_override.frappe, "has_permission", return_value=False), \
			patch.object(leave_allocation_override.frappe, "get_doc") as get_doc, \
			patch.object(leave_allocation_override.frappe.db, "set_value") as set_value:
			with self.assertRaises(frappe.PermissionError):
				leave_allocation_override.update_annual_leave_allocation("HR-LAL-1")
		get_doc.assert_not_called()
		set_value.assert_not_called()

	def test_updates_document_totals_and_ledger_together(self):
		allocation = self._allocation()
		employee = [frappe._dict(status="Active", employee_name="Test")]

		def fake_get_value(doctype, *args, **kwargs):
			if doctype == "Leave Policy Assignment":
				return "POLICY"
			return 30  # Leave Policy Detail annual_allocation

		with patch.object(leave_allocation_override.frappe, "has_permission", return_value=True), \
			patch.object(leave_allocation_override.frappe, "get_doc", return_value=allocation), \
			patch.object(leave_allocation_override.frappe.db, "get_values", return_value=employee), \
			patch.object(leave_allocation_override.frappe, "get_value", side_effect=fake_get_value), \
			patch.object(leave_allocation_override.frappe.db, "get_value", return_value=7.068), \
			patch.object(utils, "get_earned_annual_leave", return_value=3.28) as earned, \
			patch.object(leave_allocation_override.frappe.db, "set_value") as set_value, \
			patch.object(leave_allocation_override, "show_notification"), \
			patch.object(utils, "update_leave_ledger_for_paid_annual_leave") as ledger:
			leave_allocation_override.update_annual_leave_allocation("HR-LAL-1")

		# The button does not do its own arithmetic any more, it asks for the same earned figure
		# the nightly accrual uses. Two formulas meant the job overwrote the button the same night.
		earned.assert_called_once_with(allocation)
		expected = 3.28
		values = set_value.call_args.args[2]
		self.assertAlmostEqual(values["new_leaves_allocated"], expected)
		self.assertAlmostEqual(values["total_leaves_allocated"], expected)
		ledger.assert_called_once_with(allocation)
		self.assertAlmostEqual(allocation.total_leaves_allocated, expected)
