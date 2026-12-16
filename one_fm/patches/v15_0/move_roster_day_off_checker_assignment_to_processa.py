import frappe


def execute():
	# ToDos already assigned by the rules stay.
	for rule in (
		"Roster Day Off Checker - Site Supervisor",
		"Roster Day Off Checker - Project Manager",
	):
		frappe.delete_doc(
			"Assignment Rule",
			rule,
			ignore_missing=True,
			ignore_permissions=True,
		)
