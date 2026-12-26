"""WI-006051: remove the hidden "Workflow State" field from Employee.

Frappe adds this field when a Workflow is created for a DocType. Employee has no Workflow
and no Processa map, the field is empty on every Employee, and no code reads it. If a
Workflow is ever made for Employee again, Frappe creates the field again by itself.

delete_doc runs the Custom Field's on_trash, which also clears any Property Setter on the
field. The tabEmployee column is left in place.
"""

import frappe

CUSTOM_FIELD = "Employee-workflow_state"


def execute():
	if frappe.db.exists("Workflow", {"document_type": "Employee"}):
		# A Workflow on Employee needs this field; leave it alone.
		return

	if frappe.db.exists("Custom Field", CUSTOM_FIELD):
		frappe.delete_doc("Custom Field", CUSTOM_FIELD, ignore_permissions=True)

	frappe.clear_cache(doctype="Employee")
