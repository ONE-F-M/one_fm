import frappe
from frappe.permissions import add_permission, update_permission_property

from one_fm.grd.processa import retire_workflow

DOCTYPE = "Asset Repair"
WAREHOUSE_SUPERVISOR_TASK = "Assigning Warehouse Supervisor to Asset Maintenance Request"

# role -> the rights the Asset Maintenance Request map needs it to hold on Asset Repair
ROLE_RIGHTS = {
	"Employee": ("read", "write", "create"),
	"Warehouse Supervisor": ("read", "write", "submit"),
}


def execute():
	"""The Asset Maintenance Request map drives Asset Repair; the Workflow and its rules go off.

	No backfill: Asset Repairs already open are left as they are (WI-005317).
	"""
	retire_workflow(
		"Asset Repair",
		"Asset Repair",
		("Assign to GS Admin-Asset Repair", "Assign Warehouse Supervisor-Asset Repair"),
	)

	# The map's Server Script picks the Warehouse Supervisor, so the old Process Task is retired.
	frappe.db.set_value("Process Task", {"task": WAREHOUSE_SUPERVISOR_TASK}, "is_active", 0)

	add_rights()
	frappe.clear_cache(doctype=DOCTYPE)


def add_rights():
	for role, rights in ROLE_RIGHTS.items():
		if not frappe.db.exists("Role", role):
			continue
		# add_permission copies the standard perms into Custom DocPerm first when none exist.
		if not frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE, "role": role, "permlevel": 0, "if_owner": 0}):
			add_permission(DOCTYPE, role, 0)
		for ptype in rights:
			update_permission_property(DOCTYPE, role, 0, ptype, 1, validate=False)
