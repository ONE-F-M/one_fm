import frappe


def execute():
	frappe.delete_doc("Report", "Item Reservation Stock Balance", ignore_missing=True, force=True)
