import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from one_fm.custom.custom_field.employee_uniform import get_employee_uniform_custom_fields


def execute():
	create_custom_fields(get_employee_uniform_custom_fields())
	frappe.delete_doc("Workflow", "Employee Uniform", ignore_missing=True, ignore_permissions=True)
	frappe.clear_cache(doctype="Employee Uniform")

	actions = frappe.get_all(
		"Workflow Action", filters={"reference_doctype": "Employee Uniform"}, pluck="name"
	)
	if actions:
		frappe.db.delete("Workflow Action Permitted Role", {"parent": ["in", actions]})
		frappe.db.delete("Workflow Action", {"name": ["in", actions]})
