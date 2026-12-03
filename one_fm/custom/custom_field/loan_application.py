def get_loan_application_custom_fields():
	return {
		"Loan Application": [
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
				"label": "Senior Accountant",
				"fieldname": "custom_senior_accountant",
				"insert_after": "applicant",
				"fieldtype": "Link",
				"options": "User",
				"read_only": 1,
				"no_copy": 1,
			},
		]
	}
