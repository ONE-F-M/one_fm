"""
WI-005178: repair the Leave Ledger of Annual Leave allocations that the nightly accrual broke.

What happened: the nightly job committed the Leave Allocation before it rewrote the ledger, so
whenever the queue timeout killed it in that gap the allocation kept the new total while the old
ledger rows survived. HR-LAL-2026-01804 is the reported example: ledger 13.561 against a
total_leaves_allocated of 7.068.

What this script changes:
    doctype: Leave Ledger Entry
    fields: leaves, from_date, to_date, docstatus (duplicates are cancelled, never deleted)
    data change: the submitted, non expiry rows of a drifted allocation are collapsed onto one
        accrual entry so that they add up to the total_leaves_allocated of the allocation.
        Leave Allocation documents are NOT changed and missed accrual is NOT backfilled, the
        nightly job earns that back on its own from from_date.

Run it as a one off, never from patches.txt. It reports first and changes nothing until you pass
dry_run=0:

    bench execute one_fm.scripts.rebuild_annual_leave_ledger.execute
    bench execute one_fm.scripts.rebuild_annual_leave_ledger.execute --kwargs "{'dry_run': 0}"

Scope: only allocations whose period covers today, which is the same population the nightly job
serves and the only one the bug could have touched. Closed allocations are left alone on purpose.
On 2026-12-02 production held 7,528 submitted Annual Leave allocations, 5,630 of them closed, and
a sample showed 12 percent of the closed ones with a ledger that does not match the document for
reasons that predate this bug (expired carry forward against a zeroed document). Rebuilding those
to match the document would wipe real history and drive balances negative.
"""

import frappe
from frappe.query_builder.functions import Sum
from frappe.utils import cint, flt, nowdate

from one_fm.utils import update_leave_ledger_for_paid_annual_leave

BATCH_SIZE = 100

# Leave is stored to 9 decimal places, anything under this is float noise and not drift
TOLERANCE = 0.0005


def execute(dry_run=1):
	"""
	args:
		dry_run: report only (default). Pass 0 to write the repair.
	"""
	dry_run = cint(dry_run)
	today = nowdate()

	allocation = frappe.qb.DocType("Leave Allocation")
	leave_type = frappe.qb.DocType("Leave Type")
	allocations = (
		frappe.qb.from_(allocation)
		.inner_join(leave_type).on(allocation.leave_type == leave_type.name)
		.select(allocation.name, allocation.total_leaves_allocated)
		.where(leave_type.one_fm_is_paid_annual_leave == 1)
		.where(allocation.docstatus == 1)
		.where(allocation.from_date <= today)
		.where(allocation.to_date >= today)
		.orderby(allocation.name)
	).run(as_dict=True)

	if not allocations:
		print("[Rebuild Annual Leave Ledger] no active Annual Leave allocations")
		return

	names = [d.name for d in allocations]
	ledger_totals = get_ledger_totals(names)
	expiry_allocations = get_allocations_with_expiry(names)

	drifted, skipped = [], []
	for d in allocations:
		if abs(ledger_totals.get(d.name, 0) - flt(d.total_leaves_allocated)) <= TOLERANCE:
			continue
		# An expiry reversal makes "the ledger adds up to the document total" the wrong test:
		# expired leave is meant to sit below the total. Report these, never rewrite them.
		if d.name in expiry_allocations:
			skipped.append(d.name)
			continue
		drifted.append(d)

	print(f"[Rebuild Annual Leave Ledger] {len(allocations)} active, {len(drifted)} drifted, {len(skipped)} skipped (expiry rows)")
	for name in skipped:
		print(f"  skipped (has expiry rows, check by hand): {name}")
	for d in drifted:
		print(f"  {d.name}: ledger {flt(ledger_totals.get(d.name, 0)):.3f} -> document {flt(d.total_leaves_allocated):.3f}")

	if dry_run:
		print("[Rebuild Annual Leave Ledger] dry run, nothing written. Re-run with --kwargs \"{'dry_run': 0}\" to apply.")
		return

	rebuilt = 0
	for start in range(0, len(drifted), BATCH_SIZE):
		for d in drifted[start:start + BATCH_SIZE]:
			savepoint = "rebuild_annual_leave_ledger"
			frappe.db.savepoint(savepoint)
			try:
				doc = frappe.get_doc("Leave Allocation", d.name)
				update_leave_ledger_for_paid_annual_leave(doc, rebuild_carry_forward=True)
				frappe.db.release_savepoint(savepoint)
				rebuilt += 1
			except Exception:
				frappe.db.rollback(save_point=savepoint)
				frappe.log_error(
					title=f"Rebuild Leave Ledger failed for {d.name}",
					message=frappe.get_traceback(),
				)
		frappe.db.commit()

	print(f"[Rebuild Annual Leave Ledger] {rebuilt} of {len(drifted)} drifted allocations rebuilt")


def get_ledger_totals(allocation_names):
	"""Submitted, non expiry leaves per allocation. This is what has to add up to total_leaves_allocated."""
	entry = frappe.qb.DocType("Leave Ledger Entry")
	totals = {}
	for start in range(0, len(allocation_names), BATCH_SIZE):
		rows = (
			frappe.qb.from_(entry)
			.select(entry.transaction_name, Sum(entry.leaves).as_("total"))
			.where(entry.transaction_type == "Leave Allocation")
			.where(entry.docstatus == 1)
			.where(entry.is_expired == 0)
			.where(entry.transaction_name.isin(allocation_names[start:start + BATCH_SIZE]))
			.groupby(entry.transaction_name)
		).run(as_dict=True)
		totals.update({row.transaction_name: flt(row.total) for row in rows})
	return totals


def get_allocations_with_expiry(allocation_names):
	"""Allocations carrying an expiry reversal row, which this script must not rewrite."""
	entry = frappe.qb.DocType("Leave Ledger Entry")
	found = set()
	for start in range(0, len(allocation_names), BATCH_SIZE):
		rows = (
			frappe.qb.from_(entry)
			.select(entry.transaction_name)
			.distinct()
			.where(entry.transaction_type == "Leave Allocation")
			.where(entry.docstatus == 1)
			.where(entry.is_expired == 1)
			.where(entry.transaction_name.isin(allocation_names[start:start + BATCH_SIZE]))
		).run(pluck=True)
		found.update(rows)
	return found
