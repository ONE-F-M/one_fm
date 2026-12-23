import frappe
from frappe.query_builder import DocType


def execute():
	frappe.delete_doc("Workflow", "Timesheet", ignore_missing=True, ignore_permissions=True)
	rules = frappe.get_all("Assignment Rule", filters={"document_type": "Timesheet"}, pluck="name")
	if rules:
		# A ToDo still linked to a deleted rule fails link validation, so it could never be closed.
		todo = DocType("ToDo")
		frappe.qb.update(todo).set(todo.assignment_rule, None).where(todo.assignment_rule.isin(rules)).run()
		for rule in rules:
			frappe.delete_doc("Assignment Rule", rule, ignore_permissions=True)
	frappe.clear_cache(doctype="Timesheet")

	actions = frappe.get_all("Workflow Action", filters={"reference_doctype": "Timesheet"}, pluck="name")
	if actions:
		frappe.db.delete("Workflow Action Permitted Role", {"parent": ["in", actions]})
		frappe.db.delete("Workflow Action", {"name": ["in", actions]})
