import frappe


def execute():
	"""WI-004817: task actions of the Leave Cancellation Lifecycle map (Resubmit, Withdraw)."""
	for action in ("Resubmit", "Withdraw"):
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert()
