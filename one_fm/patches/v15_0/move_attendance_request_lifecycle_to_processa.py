import frappe

from one_fm.grd.processa import retire_workflow

DOCTYPE = "Attendance Request"
# Both only write the result of a removed method to the browser console.
CLIENT_SCRIPTS = ("Att Request", "Atte Req")


def execute():
	"""Hand Attendance Request to its Processa maps: switch off the Workflow and the assignment rule,
	close their open ToDos and Workflow Actions, and delete the two leftover Client Scripts."""
	retire_workflow(DOCTYPE, DOCTYPE, ("Attendance Request Approval",))
	frappe.db.set_value("ToDo", {"reference_type": DOCTYPE, "status": "Open"}, "status", "Closed")

	actions = frappe.get_all(
		"Workflow Action", filters={"reference_doctype": DOCTYPE, "status": "Open"}, pluck="name"
	)
	if actions:
		frappe.db.delete("Workflow Action Permitted Role", {"parent": ["in", actions]})
		frappe.db.delete("Workflow Action", {"name": ["in", actions]})

	for name in CLIENT_SCRIPTS:
		frappe.delete_doc("Client Script", name, ignore_missing=True, ignore_permissions=True, force=True)
