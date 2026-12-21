"""Keeps every Employee marked Store Reviewer on a shift at every hour, so app store reviewers can check in at any time."""

import frappe
from frappe.utils import today


def fill_store_reviewer_shifts():
	"""Submit today's Shift Assignment for each reviewer Shift Type each Active store reviewer does not have yet."""
	settings = frappe.get_cached_doc("Operation Settings")
	if not settings.store_reviewer_shift_types:
		return

	reviewers = frappe.get_all("Employee", filters={"is_store_reviewer": 1, "status": "Active"}, pluck="name")
	if not reviewers:
		return

	date = today()
	for reviewer in reviewers:
		assigned = frappe.get_all(
			"Shift Assignment",
			filters={"employee": reviewer, "start_date": date, "docstatus": 1, "status": "Active"},
			pluck="shift_type",
		)
		employee = frappe.db.get_value("Employee", reviewer, ["shift", "site", "project"], as_dict=True)
		shift = employee.shift if employee else None
		site = employee.site if employee else None
		project = employee.project if employee else None
		if shift:
			# Take site and project from the Operations Shift, which owns them.
			shift_details = frappe.db.get_value("Operations Shift", shift, ["site", "project"], as_dict=True)
			site = shift_details.site if shift_details else None
			project = shift_details.project if shift_details else None
		for row in settings.store_reviewer_shift_types:
			if row.shift_type in assigned:
				continue
			# "shift" is left out on purpose: its fetch from shift.shift_type would overwrite this slot's
			# shift type and make the slots overlap. It is set after submit instead.
			shift_assignment = frappe.get_doc(
				{
					"doctype": "Shift Assignment",
					"employee": reviewer,
					"shift_type": row.shift_type,
					"site": site,
					"project": project,
					"start_date": date,
					"end_date": date,
					"roster_type": "Basic",
					"status": "Active",
				}
			)
			shift_assignment.submit()
			if shift:
				shift_assignment.db_set("shift", shift)
