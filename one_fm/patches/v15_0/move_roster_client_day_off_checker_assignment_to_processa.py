import frappe


def execute():
	# The Processa map Roster Client Day Off Checker Lifecycle assigns the checker.
	# ToDos already assigned by the rules stay.
	for rule in (
		"Roster Client Day Off Checker - Site Supervisor",
		"Roster Client Day Off Checker - Project Manager",
	):
		frappe.delete_doc(
			"Assignment Rule",
			rule,
			ignore_missing=True,
			ignore_permissions=True,
		)
