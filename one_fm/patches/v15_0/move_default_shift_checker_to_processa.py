import frappe


def execute():
	# The Processa map Default Shift Checker Lifecycle - v1 assigns the checker now.
	# ToDos already assigned by the rule stay.
	frappe.delete_doc(
		"Assignment Rule",
		"Default Shift Checker -Site Supervisor",
		ignore_missing=True,
		ignore_permissions=True,
	)
