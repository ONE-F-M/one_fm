"""Keeps the store reviewer employee on a shift at every hour, so app store reviewers can check in at any time."""

import frappe
from frappe.utils import today


def fill_store_reviewer_shifts():
	"""Submit today's Shift Assignment for each reviewer Shift Type the reviewer does not have yet."""
	settings = frappe.get_cached_doc("Operation Settings")
	if not settings.store_reviewer:
		return

	date = today()
	assigned = frappe.get_all(
		"Shift Assignment",
		filters={"employee": settings.store_reviewer, "start_date": date, "docstatus": 1, "status": "Active"},
		pluck="shift_type",
	)
	operations_shift = frappe.db.get_value("Employee", settings.store_reviewer, "shift")
	for row in settings.store_reviewer_shift_types:
		if row.shift_type in assigned:
			continue
		frappe.get_doc(
			{
				"doctype": "Shift Assignment",
				"employee": settings.store_reviewer,
				"shift_type": row.shift_type,
				"shift": operations_shift,
				"start_date": date,
				"end_date": date,
				"roster_type": "Basic",
				"status": "Active",
			}
		).submit()
