import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from one_fm.custom.custom_field.appraisal import get_appraisal_custom_fields


def execute():
	"""Add the fields the Appraisal Lifecycle process writes and the Reviewed state it sets (WI-005266)."""
	create_custom_fields(get_appraisal_custom_fields(), update=True)

	if not frappe.db.exists("Workflow State", "Reviewed"):
		frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": "Reviewed", "style": "Success"}).insert(
			ignore_permissions=True
		)
