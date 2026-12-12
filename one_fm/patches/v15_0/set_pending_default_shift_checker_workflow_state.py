"""Fill workflow_state on the old Pending Default Shift Checker records a Processa Legacy Migration should move.

Only the newest record per employee and end date gets Pending, and only for a period that has not ended
and has no record a process already runs. The rest keep an empty workflow_state, so a migration skips them.
"""

import frappe
from frappe.utils import today


def execute():
	started = set(
		frappe.get_all(
			"BPMN Process Instance",
			filters={"context_doctype": "Default Shift Checker"},
			pluck="context_docname",
		)
	)
	covered = set()
	if started:
		covered = {
			(d.employee, d.end_date)
			for d in frappe.get_all(
				"Default Shift Checker",
				filters={"name": ["in", list(started)]},
				fields=["employee", "end_date"],
			)
		}
	records = frappe.get_all(
		"Default Shift Checker",
		filters={
			"status": "Pending",
			"docstatus": 0,
			"end_date": [">=", today()],
			"workflow_state": ["is", "not set"],
		},
		fields=["name", "employee", "end_date"],
		order_by="creation desc",
	)
	newest = {}
	for d in records:
		if (d.employee, d.end_date) not in covered:
			newest.setdefault((d.employee, d.end_date), d.name)
	if newest:
		frappe.db.set_value(
			"Default Shift Checker",
			{"name": ["in", list(newest.values())]},
			"workflow_state",
			"Pending",
			update_modified=False,
		)
