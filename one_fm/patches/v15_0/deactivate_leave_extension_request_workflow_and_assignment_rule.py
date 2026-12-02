import frappe

# The Processa Leave Extension Lifecycle map drives every state change and assigns the approver
# task. An active Workflow adds Actions that move the request without the process instance, and
# the assignment rule would assign the approver a second time. Safe to run when either record
# is already gone.
WORKFLOW = "Leave Extension Request"
ASSIGNMENT_RULE = "Leave Extension Request - Approver"


def execute():
	if frappe.db.exists("Workflow", WORKFLOW):
		frappe.db.set_value("Workflow", WORKFLOW, "is_active", 0)
		frappe.cache.hdel("workflow", WORKFLOW)

	if frappe.db.exists("Assignment Rule", ASSIGNMENT_RULE):
		frappe.db.set_value("Assignment Rule", ASSIGNMENT_RULE, "disabled", 1)

	frappe.clear_cache(doctype="Leave Extension Request")
