import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from one_fm.custom.custom_field.item import get_item_custom_fields


def execute():
	"""Flag Items that are already Approved and disabled, so only a new deactivation starts the Item Deactivation Lifecycle map."""
	create_custom_fields(get_item_custom_fields())
	frappe.db.set_value(
		"Item",
		{"workflow_state": "Approved", "disabled": 1},
		"deactivation_recorded",
		1,
		update_modified=False,
	)
