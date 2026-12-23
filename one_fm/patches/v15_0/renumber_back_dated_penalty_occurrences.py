"""WI-006109 / HD 1993616: penalties entered after a later dated penalty of the same type restarted
at occurrence 1, so their deduction days were too low. Renumber, in date order, every penalty
that is not deducted yet for each employee and penalty type with a penalty created since
2026-10-01, when deduction days moved to issuance, and bring the ledger rows in line. Earlier
penalties of the same type count toward the number (HR decision on HD 1993616).

Deducted penalties and those marked Deduction Not Applicable are not changed. Running it again
changes nothing.
"""

import frappe
from frappe.query_builder import DocType

from one_fm.legal.doctype.penalty.penalty import (
	DEDUCTION_AT_ISSUANCE_FROM,
	MAX_OCCURRENCE,
	renumber_occurrences,
	sync_ledger,
)

SINCE = DEDUCTION_AT_ISSUANCE_FROM


def execute():
	Penalty, Details = DocType("Penalty"), DocType("Penalty Issuance Details")
	pairs = (
		frappe.qb.from_(Details)
		.join(Penalty).on(Details.parent == Penalty.name)
		.select(Penalty.recipient_employee, Details.penalty_type)
		.distinct()
		.where(
			(Details.parenttype == "Penalty")
			& (Penalty.creation >= SINCE)
			& Penalty.recipient_employee.isnotnull()
			& Details.penalty_type.isnotnull()
		)
	).run()

	changed = set()
	for employee, penalty_type in pairs:
		# One employee's bad data must not stop the migrate or the other employees.
		frappe.db.savepoint("renumber_penalty_pair")
		try:
			renumbered = renumber_occurrences(employee, penalty_type)
			sync_ledger(renumbered)
		except frappe.QueryDeadlockError:
			# The whole transaction is gone; stop so the migrate can simply be run again.
			raise
		except Exception:
			frappe.db.rollback(save_point="renumber_penalty_pair")
			frappe.log_error(
				title=f"Renumber penalty occurrences failed: {employee} / {penalty_type}",
				message=frappe.get_traceback(),
			)
		else:
			frappe.db.release_savepoint("renumber_penalty_pair")
			changed |= renumbered

	termination = frappe.get_all(
		"Penalty Issuance Details",
		filters={
			"parenttype": "Penalty",
			"parent": ["in", list(changed) or [""]],
			"occurence_number": [">=", MAX_OCCURRENCE],
		},
		pluck="parent",
	)
	print(f"Renumbered penalties with changed deduction days: {len(changed)}")
	if termination:
		print("Now at the Termination level, for HR to review: " + ", ".join(sorted(set(termination))))
