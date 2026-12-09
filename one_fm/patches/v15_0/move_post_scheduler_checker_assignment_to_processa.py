import frappe
import frappe.permissions


def execute():
	# ToDos already assigned by the rules stay.
	for rule in (
		"Post Scheduler Checker - Project Manager",
		"Post Schedule Checker - Site Supervisor",
		"Post Schedule Checker - Project Manager",
	):
		frappe.delete_doc(
			"Assignment Rule",
			rule,
			ignore_missing=True,
			ignore_permissions=True,
		)

	# Sites already hold Custom DocPerm rows for this DocType, so the DocType JSON alone does not reach them.
	for role in ("Site Supervisor", "Project Manager"):
		frappe.permissions.add_permission("Post Scheduler Checker", role, 0)
		for ptype in ("read", "write"):
			frappe.permissions.update_permission_property(
				"Post Scheduler Checker", role, 0, ptype, 1
			)
