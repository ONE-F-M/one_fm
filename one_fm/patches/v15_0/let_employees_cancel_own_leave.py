import frappe
from frappe.permissions import add_permission, update_permission_property

DOCTYPE = "Leave Application"


def execute():
	"""Employees can request a cancel of their own approved leave; Employee user permissions keep it to their own records."""
	# add_permission copies the standard perms into Custom DocPerm first when none exist.
	if not frappe.db.exists(
		"Custom DocPerm", {"parent": DOCTYPE, "role": "Employee", "permlevel": 0, "if_owner": 0}
	):
		add_permission(DOCTYPE, "Employee", 0)
	update_permission_property(DOCTYPE, "Employee", 0, "cancel", 1, validate=False)
