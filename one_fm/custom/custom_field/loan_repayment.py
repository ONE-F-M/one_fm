def get_loan_repayment_custom_fields():
	return {
		"Loan Repayment": [
			{
				"label": "Workflow State",
				"fieldname": "workflow_state",
				"fieldtype": "Link",
				"options": "Workflow State",
				"hidden": 1,
				"allow_on_submit": 1,
				"no_copy": 1,
			},
			{
				"label": "Source",
				"fieldname": "custom_source",
				"insert_after": "against_loan",
				"fieldtype": "Select",
				"options": "\nManual\nAdditional Repayment",
				"hidden": 1,
				"read_only": 1,
				"no_copy": 1,
			},
		]
	}
