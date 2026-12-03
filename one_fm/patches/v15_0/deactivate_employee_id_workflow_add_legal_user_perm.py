import frappe

DOCTYPE = "Employee ID"
ROLE = "Legal User"
PERMS = {"read": 1, "write": 1, "submit": 1, "cancel": 1}


def execute():
	"""The Employee ID Lifecycle map in Processa now drives the Employee ID card.

	- Deactivate the legacy Workflow "Employee ID" (the map owns every state).
	- Give Legal User a Custom DocPerm on Employee ID so the Legal User lane of the
	  map can review the card (read, write, submit, cancel).

	Idempotent: safe to run when the workflow is missing/already inactive and when the
	permission already exists.
	"""
	if frappe.db.exists("Workflow", DOCTYPE):
		frappe.db.set_value("Workflow", DOCTYPE, "is_active", 0, update_modified=False)

	if frappe.db.exists("Role", ROLE):
		existing = frappe.db.get_value(
			"Custom DocPerm",
			{"parent": DOCTYPE, "role": ROLE, "permlevel": 0},
			"name",
		)
		if existing:
			frappe.db.set_value("Custom DocPerm", existing, PERMS, update_modified=False)
		else:
			frappe.get_doc({
				"doctype": "Custom DocPerm",
				"parent": DOCTYPE,
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": ROLE,
				"permlevel": 0,
				**PERMS,
			}).insert(ignore_permissions=True)

	frappe.clear_cache(doctype=DOCTYPE)
