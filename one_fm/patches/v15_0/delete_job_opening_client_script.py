import frappe


def execute():
	"""Delete the disabled Client Script "Job Opening-Client", an old copy of the Job Opening form JS."""
	if frappe.db.exists("Client Script", "Job Opening-Client"):
		frappe.delete_doc("Client Script", "Job Opening-Client", ignore_permissions=True, force=True)
