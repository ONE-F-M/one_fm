import frappe
from frappe.permissions import add_permission, update_permission_property

from one_fm.grd.processa import retire_workflow

DOCTYPE = "Employee ID"
ROLE = "Legal User"


def execute():
	"""The Employee ID Lifecycle map drives the card. Legal User acts on its Legal tasks."""
	retire_workflow(DOCTYPE, DOCTYPE, ())
	if not frappe.db.exists("Role", ROLE):
		return
	# add_permission copies the standard perms into Custom DocPerm first when none exist.
	if not frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE, "role": ROLE, "permlevel": 0, "if_owner": 0}):
		add_permission(DOCTYPE, ROLE, 0)
	for ptype in ("read", "write", "submit", "cancel"):
		update_permission_property(DOCTYPE, ROLE, 0, ptype, 1, validate=False)
	frappe.clear_cache(doctype=DOCTYPE)
