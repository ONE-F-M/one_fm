import frappe

# The Arrival and Deployment Lifecycle map moves the record and assigns every task. The Workflow record stays,
# because apply_workflow reads its state names, but it is off so its Actions cannot move the record.


def execute():
	if frappe.db.exists("Workflow", "Arrival and Deployment"):
		frappe.db.set_value("Workflow", "Arrival and Deployment", "is_active", 0)
		frappe.cache.hdel("workflow", "Arrival and Deployment")

	# The map sets Draft on its own copy during the insert, so the form would show a blank state until reloaded
	if frappe.db.exists("Custom Field", "Arrival and Deployment-workflow_state"):
		frappe.db.set_value("Custom Field", "Arrival and Deployment-workflow_state", "default", "Draft")

	frappe.clear_cache(doctype="Arrival and Deployment")
