"""WI-006051: remove "Employee Image" (custom_employee_image) from Employee.

An Image field stores nothing: it only displayed custom_employee_photo, removed just before
this. No code reads it. Employee ID is not affected: its photo is employee_image_link,
fetched from the standard Employee "image" field, and its own field named employee_image
displays that, not this one.

work_permit_salary was placed after this field; it moves to work_permit, the field this one
sat after, so the form keeps its layout.
"""

import frappe

CUSTOM_FIELD = "Employee-custom_employee_image"
FOLLOWER = "Employee-work_permit_salary"
NEW_ANCHOR = "work_permit"


def execute():
	if frappe.db.get_value("Custom Field", FOLLOWER, "insert_after") == "custom_employee_image":
		frappe.db.set_value("Custom Field", FOLLOWER, "insert_after", NEW_ANCHOR)

	if frappe.db.exists("Custom Field", CUSTOM_FIELD):
		frappe.delete_doc("Custom Field", CUSTOM_FIELD, ignore_permissions=True)

	frappe.clear_cache(doctype="Employee")
