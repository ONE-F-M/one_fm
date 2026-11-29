def get_trip_request_custom_fields():
	return {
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
