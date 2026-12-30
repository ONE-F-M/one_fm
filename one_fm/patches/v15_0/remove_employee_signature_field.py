"""WI-006051: remove "Employee Signature" (employee_signature) from Employee.

Eight Employees have a value, two of them active. The only writer was Electronic Signature
Declaration (on update after submit, for an existing employee), last used in January 2024;
that copy step is removed in the same change, and the signatures are still on the
declaration records themselves. The only reader was fetch_employee_signature, a whitelisted
method that nothing called and that let any user read any employee's signature; it is
removed too.

children_details_section was placed after this field; it moves to health_details, the field
this one sat after, so the form keeps its layout.

delete_doc runs the Custom Field's on_trash, which also clears any Property Setter on the
field. The tabEmployee column is left in place, so the eight stored signatures are kept.
"""

import frappe

CUSTOM_FIELD = "Employee-employee_signature"
FOLLOWER = "Employee-children_details_section"
NEW_ANCHOR = "health_details"


def execute():
	if frappe.db.get_value("Custom Field", FOLLOWER, "insert_after") == "employee_signature":
		frappe.db.set_value("Custom Field", FOLLOWER, "insert_after", NEW_ANCHOR)

	if frappe.db.exists("Custom Field", CUSTOM_FIELD):
		frappe.delete_doc("Custom Field", CUSTOM_FIELD, ignore_permissions=True)

	frappe.clear_cache(doctype="Employee")
