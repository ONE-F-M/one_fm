import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from one_fm.custom.custom_field.item import get_item_custom_fields


def execute():
	# The workflow_state and disabled values already on Item stay; Processa takes over from here.
	create_custom_fields(get_item_custom_fields())
	frappe.delete_doc("Workflow", "Item", ignore_missing=True, ignore_permissions=True)
	frappe.clear_cache(doctype="Item")

	actions = frappe.get_all("Workflow Action", filters={"reference_doctype": "Item"}, pluck="name")
	if actions:
		frappe.db.delete("Workflow Action Permitted Role", {"parent": ["in", actions]})
		frappe.db.delete("Workflow Action", {"name": ["in", actions]})
