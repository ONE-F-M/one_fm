import frappe


def execute():
	# Employee Daily Action loads ToDo by allocated_to and date (the "Due Date" field).
	frappe.db.add_index("ToDo", ["allocated_to", "date"], "allocated_to_date")
