"""WI-006051: remove "Bank Account" from Employee.

Every value in this field points at a Bank Account whose party is that same Employee, so the
link holds nothing that the Bank Account records do not already have. Payroll and the salary
reports find the account by party, not through this field. The only writer was a Bank
Account after_insert hook, removed in the same change.

column_break_120 was placed after bank_account; it moves to job_offer_salary_structure, the
field bank_account itself sat after, so the form keeps its layout.

delete_doc runs the Custom Field's on_trash, which also clears any Property Setter on the
field. The tabEmployee column is left in place.
"""

import frappe

CUSTOM_FIELD = "Employee-bank_account"
COLUMN_BREAK = "Employee-column_break_120"
NEW_ANCHOR = "job_offer_salary_structure"


def execute():
	if frappe.db.get_value("Custom Field", COLUMN_BREAK, "insert_after") == "bank_account":
		frappe.db.set_value("Custom Field", COLUMN_BREAK, "insert_after", NEW_ANCHOR)

	if frappe.db.exists("Custom Field", CUSTOM_FIELD):
		frappe.delete_doc("Custom Field", CUSTOM_FIELD, ignore_permissions=True)

	frappe.clear_cache(doctype="Employee")
