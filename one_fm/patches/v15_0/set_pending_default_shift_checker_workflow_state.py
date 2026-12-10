"""Fill workflow_state on the old Pending Default Shift Checker records a Processa Legacy Migration should move.

Only the newest record per employee and end date gets Pending, and only for a period that has not ended.
Duplicates and ended periods keep an empty workflow_state, so a migration leaves them out.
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
		if d.name not in started:
			newest.setdefault((d.employee, d.end_date), d.name)
	if newest:
		frappe.db.set_value(
			"Default Shift Checker",
			{"name": ["in", list(newest.values())]},
			"workflow_state",
			"Pending",
			update_modified=False,
		)
