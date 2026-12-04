import frappe

DOCTYPE = "Employee Resignation Withdrawal"


def execute():
	"""WI-004965: the Employee Resignation Withdrawal process now runs in Processa.

	Switch off the Frappe workflow and the assignment rules it drove, and close the ToDos they left open.
	"""
	if frappe.db.exists("Workflow", DOCTYPE):
		frappe.db.set_value("Workflow", DOCTYPE, "is_active", 0, update_modified=False)

	for rule in frappe.get_all("Assignment Rule", filters={"document_type": DOCTYPE}, pluck="name"):
		frappe.db.set_value("Assignment Rule", rule, "disabled", 1, update_modified=False)

	for todo in frappe.get_all("ToDo", filters={"reference_type": DOCTYPE, "status": "Open"}, pluck="name"):
		frappe.db.set_value("ToDo", todo, "status", "Closed", update_modified=False)

	frappe.clear_cache(doctype=DOCTYPE)
