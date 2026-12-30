import frappe

DOCTYPE = "Employee Checkin Issue"
ASSIGNMENT_RULE = "Employee Checkin Issue Approval"
TICKET_TYPE = "Checkin Issue"


def execute():
	todos = frappe.get_all(
		"ToDo", filters={"reference_type": DOCTYPE, "assignment_rule": ASSIGNMENT_RULE}, pluck="name"
	)
	for todo in todos:
		frappe.delete_doc("ToDo", todo, ignore_permissions=True, force=True)

	frappe.delete_doc("Assignment Rule", ASSIGNMENT_RULE, ignore_missing=True, ignore_permissions=True)
	frappe.delete_doc("Workflow", DOCTYPE, ignore_missing=True, ignore_permissions=True)
	frappe.clear_cache(doctype=DOCTYPE)

	actions = frappe.get_all("Workflow Action", filters={"reference_doctype": DOCTYPE}, pluck="name")
	if actions:
		frappe.db.delete("Workflow Action Permitted Role", {"parent": ["in", actions]})
		frappe.db.delete("Workflow Action", {"name": ["in", actions]})

	if not frappe.db.exists("HD Ticket Type", TICKET_TYPE):
		frappe.get_doc({"doctype": "HD Ticket Type", "__newname": TICKET_TYPE}).insert(ignore_permissions=True)
