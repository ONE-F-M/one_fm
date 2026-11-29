from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from one_fm.custom.custom_field.trip_request import get_trip_request_custom_fields


def execute():
	# The Trip Request Lifecycle map sets workflow_state.
	create_custom_fields(get_trip_request_custom_fields())
