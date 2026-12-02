import frappe
from frappe.query_builder.functions import Sum
from frappe.utils import flt

from one_fm.utils import update_leave_ledger_for_paid_annual_leave

BATCH_SIZE = 100


def execute():
	"""
	WI-005178: the nightly Annual Leave accrual was killed part way through and left duplicate
	Leave Ledger Entries (e.g. HR-LAL-2026-01804: ledger 13.561 against total_leaves_allocated 7.068).

	Finds every submitted Annual Leave allocation whose submitted ledger entries do not add up to
	total_leaves_allocated and rebuilds its ledger from the document: one carry forward row for
	unused_leaves (when there is any) and one row for the rest. Document values are not changed.

	Registered in post_model_sync at the end of patches.txt so it only runs on `bench migrate`
	after the code fix (batched atomic nightly job) has shipped; run earlier, the old job would
	recreate the drift. This does NOT backfill missed accrual.
	"""
	allocation = frappe.qb.DocType("Leave Allocation")
	leave_type = frappe.qb.DocType("Leave Type")
	allocations = (
		frappe.qb.from_(allocation)
		.inner_join(leave_type).on(allocation.leave_type == leave_type.name)
		.select(allocation.name, allocation.total_leaves_allocated)
		.where(leave_type.one_fm_is_paid_annual_leave == 1)
		.where(allocation.docstatus == 1)
		.orderby(allocation.name)
	).run(as_dict=True)

	if not allocations:
		return

	entry = frappe.qb.DocType("Leave Ledger Entry")
	sums = (
		frappe.qb.from_(entry)
		.select(entry.transaction_name, frappe.query_builder.functions.Sum(entry.leaves).as_("total"))
		.where(entry.transaction_type == "Leave Allocation")
		.where(entry.docstatus == 1)
		.where(entry.is_expired == 0)
		.groupby(entry.transaction_name)
	).run(as_dict=True)
	ledger_totals = {row.transaction_name: flt(row.total) for row in sums}

	drifted = [
		d.name for d in allocations
		if abs(ledger_totals.get(d.name, 0) - flt(d.total_leaves_allocated)) > 0.0005
	]

	rebuilt = 0
	for start in range(0, len(drifted), BATCH_SIZE):
		for name in drifted[start:start + BATCH_SIZE]:
			savepoint = "rebuild_annual_leave_ledger"
			frappe.db.savepoint(savepoint)
			try:
				doc = frappe.get_doc("Leave Allocation", name)
				update_leave_ledger_for_paid_annual_leave(doc, rebuild_carry_forward=True)
				frappe.db.release_savepoint(savepoint)
				rebuilt += 1
			except Exception:
				frappe.db.rollback(save_point=savepoint)
				frappe.log_error(
					title=f"Rebuild Leave Ledger failed for {name}",
					message=frappe.get_traceback(),
				)
		frappe.db.commit()

	print(f"[Rebuild Annual Leave Ledger] {rebuilt} of {len(drifted)} drifted allocations rebuilt")
