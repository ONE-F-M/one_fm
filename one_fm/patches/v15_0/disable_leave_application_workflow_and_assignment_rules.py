import frappe

# The Leave Application Lifecycle Processa map replaces the Workflow and these
# six Assignment Rules. They are disabled, not deleted, so they can be switched
# back on if the map has to be rolled back.
LEAVE_APPLICATION_ASSIGNMENT_RULES = [
	"Leave Application - Pending HR",
	"Leave Application Pending Approver",
	"Leave Application Pending Reliever",
	"Leave Application - New Dates Proposed",
	"Leave Application - Pending Confirmation",
	"Leave Application - Approved",
]


def execute():
	if frappe.db.exists("Workflow", "Leave Application"):
		frappe.db.set_value("Workflow", "Leave Application", "is_active", 0)

	for rule in LEAVE_APPLICATION_ASSIGNMENT_RULES:
		if frappe.db.exists("Assignment Rule", rule):
			frappe.db.set_value("Assignment Rule", rule, "disabled", 1)

	# The map's Reject path sets the Rejected state through the Reject action.
	if not frappe.db.exists("Workflow State", "Rejected"):
		frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": "Rejected"}).insert(ignore_permissions=True)
	if not frappe.db.exists("Workflow Action Master", "Reject"):
		frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": "Reject"}).insert(ignore_permissions=True)

	frappe.clear_cache(doctype="Leave Application")
