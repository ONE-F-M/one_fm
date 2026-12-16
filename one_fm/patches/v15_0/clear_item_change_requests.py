import frappe


def execute():
	"""Clear the change request flag on every Item, so only a new request starts the Item Amendment Lifecycle map."""
	frappe.db.set_value("Item", {"change_request": 1}, "change_request", 0, update_modified=False)
