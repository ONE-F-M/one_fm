import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter


def execute():
	# Task actions of the Route Plan Lifecycle map; "Return To Draft" already exists.
	for action in ("Activate", "Expire"):
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert(
				ignore_permissions=True
			)

	# The map owns the status; a Desk save cannot change it.
	make_property_setter("Route Plan", "status", "read_only", 1, "Check", validate_fields_for_doctype=False)
