"""WI-006051: remove "Employee Photo" (custom_employee_photo) from Employee.

One Employee has a value, and that employee has left. The only code was the Employee form
script showing the field to GRD Supervisors, removed in the same change. Employee ID and
its print formats take the photo from the standard Employee "image" field, which is not
touched. "Employee Image" (custom_employee_image) only displays this field and is removed
next.

delete_doc runs the Custom Field's on_trash, which also clears any Property Setter on the
field. The tabEmployee column is left in place, so the one stored file link is kept.
"""

import frappe

CUSTOM_FIELD = "Employee-custom_employee_photo"


def execute():
	if frappe.db.exists("Custom Field", CUSTOM_FIELD):
		frappe.delete_doc("Custom Field", CUSTOM_FIELD, ignore_permissions=True)

	frappe.clear_cache(doctype="Employee")
