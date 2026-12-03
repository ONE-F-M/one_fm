import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from one_fm.custom.custom_field.loan_application import get_loan_application_custom_fields


def execute():
	# The workflow_state values and the ToDos already assigned by the rule stay.
	create_custom_fields(get_loan_application_custom_fields())
	frappe.delete_doc(
		"Assignment Rule",
		"Review and Approve Loan Application - Senior Accountant",
		ignore_missing=True,
		ignore_permissions=True,
	)
	frappe.delete_doc("Workflow", "Loan Application", ignore_missing=True, ignore_permissions=True)
	frappe.clear_cache(doctype="Loan Application")

	actions = frappe.get_all(
		"Workflow Action", filters={"reference_doctype": "Loan Application"}, pluck="name"
	)
	if actions:
		frappe.db.delete("Workflow Action Permitted Role", {"parent": ["in", actions]})
		frappe.db.delete("Workflow Action", {"name": ["in", actions]})
