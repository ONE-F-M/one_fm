import frappe

CLIENT_SCRIPT = "Job Opening-Client"


def execute():
	"""WI-003529: delete the Client Script "Job Opening-Client".

	It is an old, disabled copy of the Job Opening form JS (disabled since 2020) and is
	not in fixtures. Does nothing if the script is already gone.
	"""
	if frappe.db.exists("Client Script", CLIENT_SCRIPT):
		frappe.delete_doc("Client Script", CLIENT_SCRIPT, ignore_permissions=True, force=True)
