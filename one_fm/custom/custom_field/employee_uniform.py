def get_employee_uniform_custom_fields():
	return {
		"Employee Uniform": [
			{
				"label": "Workflow State",
				"fieldname": "workflow_state",
				"fieldtype": "Link",
				"options": "Workflow State",
				"hidden": 1,
				"allow_on_submit": 1,
				"no_copy": 1,
			}
		]
	}
