import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from one_fm.custom.custom_field.asset_movement import get_asset_movement_custom_fields


def execute():
	"""Add the Asset Movement handover custom fields.

	The workflow and assignment rule this patch used to create are now the Processa map
	"Asset Issue Lifecycle - v1" (see move_asset_movement_lifecycle_to_processa).
	"""
	# Add custom fields (Handover Employee User, Reason for Rejection)
	create_custom_fields(get_asset_movement_custom_fields())
