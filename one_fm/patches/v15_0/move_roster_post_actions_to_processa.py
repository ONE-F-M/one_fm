import frappe


def execute():
	# The Processa map Roster Post Action Lifecycle - v1 assigns, closes and emails now.
	# ToDos already assigned by the rule stay.
	frappe.delete_doc(
		"Assignment Rule",
		"Roster Post Actions - Site Supervisor",
		ignore_missing=True,
		ignore_permissions=True,
	)
