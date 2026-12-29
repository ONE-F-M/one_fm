"""WI-006051: remove "Duration of Work Permit (in Years)" from Employee.

The field is empty for every Employee, and nothing writes to it. Work Permit and Medical
Insurance fetched it, so they always got a blank; those fetch_from links are removed in the
same change, and both DocTypes keep their own field.

delete_doc runs the Custom Field's on_trash, which also clears any Property Setter on the
field. The tabEmployee column is left in place, so nothing stored is destroyed.
"""

import frappe

CUSTOM_FIELD = "Employee-one_fm_duration_of_work_permit"


def execute():
	if frappe.db.exists("Custom Field", CUSTOM_FIELD):
		frappe.delete_doc("Custom Field", CUSTOM_FIELD, ignore_permissions=True)

	frappe.clear_cache(doctype="Employee")
