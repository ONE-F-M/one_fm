import frappe
from frappe.permissions import add_permission, update_permission_property

from one_fm.grd.processa import retire_workflow

DOCTYPE = "Employee Schedule"
WORKFLOW = "Employee Schedule Suspension"
# The DSOT Digest and DSOT Expiry timer maps replace these jobs.
SCHEDULED_JOB_TYPES = (
	"dsot_notification.send_daily_dsot_digest",
	"employee_schedule.reject_expired_dsot_requests",
)
# Roster page actions run as map scripts, which save with the acting user's permissions.
SHIFT_MANAGER = "Shift Manager"


def execute():
	"""Hand Employee Schedule approvals and roster writes to their Processa maps.

	Pending DSOT and suspension rows are started on the approval map by Processa Legacy
	Migration. Safe to rerun.
	"""
	retire_workflow(DOCTYPE, WORKFLOW, ())

	for name in SCHEDULED_JOB_TYPES:
		if frappe.db.exists("Scheduled Job Type", name):
			frappe.delete_doc("Scheduled Job Type", name, ignore_permissions=True, force=True, delete_permanently=True)

	if frappe.db.exists("Role", SHIFT_MANAGER):
		# add_permission copies the standard perms into Custom DocPerm first when none exist.
		if not frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE, "role": SHIFT_MANAGER, "permlevel": 0, "if_owner": 0}):
			add_permission(DOCTYPE, SHIFT_MANAGER, 0)
		for ptype in ("read", "write", "create"):
			update_permission_property(DOCTYPE, SHIFT_MANAGER, 0, ptype, 1, validate=False)
		frappe.clear_cache(doctype=DOCTYPE)
