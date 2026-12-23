import frappe
from frappe.query_builder import DocType


def execute():
	frappe.delete_doc("Workflow", "Attendance Check", ignore_missing=True, ignore_permissions=True)
	rules = frappe.get_all("Assignment Rule", filters={"document_type": "Attendance Check"}, pluck="name")
	if rules:
		finished_todos = get_open_todos_of_finished_checks(rules)
		# A ToDo still linked to a deleted rule fails link validation, so it could never be closed.
		todo = DocType("ToDo")
		frappe.qb.update(todo).set(todo.assignment_rule, None).where(todo.assignment_rule.isin(rules)).run()
		for name in finished_todos:
			doc = frappe.get_doc("ToDo", name)
			doc.status = "Closed"
			doc.save(ignore_permissions=True)
		for rule in rules:
			frappe.delete_doc("Assignment Rule", rule, ignore_permissions=True)
	frappe.clear_cache(doctype="Attendance Check")

	actions = frappe.get_all(
		"Workflow Action", filters={"reference_doctype": "Attendance Check"}, pluck="name"
	)
	if actions:
		frappe.db.delete("Workflow Action Permitted Role", {"parent": ["in", actions]})
		frappe.db.delete("Workflow Action", {"name": ["in", actions]})


def get_open_todos_of_finished_checks(rules):
	"""Open rule ToDos on Attendance Checks that are already submitted or cancelled."""
	todo = DocType("ToDo")
	check = DocType("Attendance Check")
	return (
		frappe.qb.from_(todo)
		.join(check)
		.on(check.name == todo.reference_name)
		.select(todo.name)
		.where(todo.reference_type == "Attendance Check")
		.where(todo.status == "Open")
		.where(todo.assignment_rule.isin(rules))
		.where(check.docstatus != 0)
	).run(pluck=True)
