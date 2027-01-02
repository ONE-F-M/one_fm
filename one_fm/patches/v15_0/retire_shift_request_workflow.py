import frappe
from frappe.permissions import add_permission, update_permission_property

from one_fm.grd.processa import retire_workflow

DOCTYPE = "Shift Request"
CANCEL_ROLES = ("Attendance Manager", "System Manager")


def execute():
	"""Hand Shift Request to its Processa map.

	Switches off the Workflow and every Assignment Rule on the doctype, closes the open ToDos
	those rules made and lets the roles that may cancel an approved request ask for it. Safe to rerun.
	"""
	rules = frappe.get_all("Assignment Rule", filters={"document_type": DOCTYPE}, pluck="name")
	retire_workflow(DOCTYPE, DOCTYPE, rules)
	if rules:
		frappe.db.set_value(
			"ToDo",
			{"reference_type": DOCTYPE, "assignment_rule": ["in", rules], "status": "Open"},
			"status",
			"Closed",
		)
	grant_cancel()


def grant_cancel():
	for role in CANCEL_ROLES:
		if not frappe.db.exists("Role", role):
			continue
		# add_permission copies the standard perms into Custom DocPerm first when none exist.
		if not frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE, "role": role, "permlevel": 0, "if_owner": 0}):
			add_permission(DOCTYPE, role, 0)
		for right in ("write", "submit", "cancel"):
			update_permission_property(DOCTYPE, role, 0, right, 1, validate=False)
	frappe.clear_cache(doctype=DOCTYPE)
