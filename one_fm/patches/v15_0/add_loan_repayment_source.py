from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from one_fm.custom.custom_field.loan_repayment import get_loan_repayment_custom_fields


def execute():
	create_custom_fields(get_loan_repayment_custom_fields())
