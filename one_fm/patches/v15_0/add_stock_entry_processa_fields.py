from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from one_fm.custom.custom_field.stock_entry import get_stock_entry_custom_fields

PROCESSA_FIELDS = ("workflow_state", "custom_source")


def execute():
	"""Add the workflow state and source fields the Stock Entry Processa maps need."""
	fields = [
		field
		for field in get_stock_entry_custom_fields()["Stock Entry"]
		if field["fieldname"] in PROCESSA_FIELDS
	]
	create_custom_fields({"Stock Entry": fields}, update=True)
