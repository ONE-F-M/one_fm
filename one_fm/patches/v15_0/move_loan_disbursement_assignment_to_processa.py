import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from one_fm.custom.custom_field.loan_disbursement import get_loan_disbursement_custom_fields


def execute():
    # The Loan Disbursement Lifecycle process assigns the Senior Accountant through this field; the rule assigned them a second time.
    create_custom_fields(get_loan_disbursement_custom_fields())
    frappe.delete_doc(
        "Assignment Rule", "Action Loan Disbursement - Senior Accountant", ignore_missing=True, ignore_permissions=True
    )
