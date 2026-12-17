import frappe


def execute():
	frappe.delete_doc("Workflow", "Attendance Check", ignore_missing=True, ignore_permissions=True)
	frappe.delete_doc(
		"Assignment Rule",
		"Action Attendance Check - Approver",
		ignore_missing=True,
		ignore_permissions=True,
	)
	frappe.clear_cache(doctype="Attendance Check")

	actions = frappe.get_all(
		"Workflow Action", filters={"reference_doctype": "Attendance Check"}, pluck="name"
	)
	if actions:
		frappe.db.delete("Workflow Action Permitted Role", {"parent": ["in", actions]})
		frappe.db.delete("Workflow Action", {"name": ["in", actions]})
