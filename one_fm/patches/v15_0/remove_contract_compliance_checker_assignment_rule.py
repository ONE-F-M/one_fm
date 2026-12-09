import frappe


def execute():
	# ToDos already assigned by the rule stay.
	frappe.delete_doc(
		"Assignment Rule",
		"Contract Compliance Checker - Project Manager",
		ignore_missing=True,
		ignore_permissions=True,
	)
