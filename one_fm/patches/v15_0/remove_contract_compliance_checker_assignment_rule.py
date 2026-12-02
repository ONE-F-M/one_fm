import frappe


def execute():
	# The Processa map "Contract Compliance Checker Lifecycle - v1" assigns the checker; ToDos stay.
	frappe.delete_doc(
		"Assignment Rule",
		"Contract Compliance Checker - Project Manager",
		ignore_missing=True,
		ignore_permissions=True,
	)
