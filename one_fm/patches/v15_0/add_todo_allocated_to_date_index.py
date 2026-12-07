import frappe


def execute():
	frappe.db.add_index("ToDo", ["allocated_to", "date"], "allocated_to_date")
