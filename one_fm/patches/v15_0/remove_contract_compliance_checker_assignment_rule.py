import frappe


def execute():
	# The Processa map "Contract Compliance Checker Lifecycle - v1" assigns the checker
	# itself (task "Review & Fix Roster to Match Contract"); the rule would assign it a
	# second time. Existing ToDos are left untouched.
	frappe.delete_doc(
		"Assignment Rule",
		"Contract Compliance Checker - Project Manager",
		ignore_missing=True,
		ignore_permissions=True,
	)
