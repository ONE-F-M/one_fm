from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
	# The Trip Request Lifecycle map sets workflow_state. Trip Request has no such
	# field, so the process would have nowhere to record its state.
	#
	# create_custom_fields creates the field when it is missing and updates it in
	# place when it exists, so re-running this patch changes nothing.
	create_custom_fields(
		{
			"Trip Request": [
				{
					"fieldname": "workflow_state",
					"label": "Workflow State",
					"fieldtype": "Link",
					"options": "Workflow State",
					"insert_after": "amended_from",
					"hidden": 1,
					"no_copy": 1,
					"allow_on_submit": 1,
					"read_only": 1,
				}
			]
		}
	)
