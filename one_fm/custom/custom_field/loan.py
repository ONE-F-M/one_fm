def get_loan_custom_fields():
	return {
		"Loan": [
			{
				"label": "Senior Accountant",
				"fieldname": "custom_senior_accountant",
				"insert_after": "applicant",
				"fieldtype": "Link",
				"options": "User",
				"read_only": 1,
				"no_copy": 1,
			}
		]
	}
