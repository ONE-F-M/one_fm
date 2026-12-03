import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.loan import get_loan_custom_fields
from one_fm.patches.v15_0.move_loan_booking_assignment_to_processa import execute
from one_fm.setup.custom_field import get_custom_fields

RULE = "Action Loan Booking - Senior Accountant"
FIELD = "Loan-custom_senior_accountant"


def make_rule():
	if frappe.db.exists("Assignment Rule", RULE):
		return
	frappe.get_doc(
		{
			"doctype": "Assignment Rule",
			"name": RULE,
			"document_type": "Loan",
			"priority": 0,
			"disabled": 0,
			"description": "A Loan requires your action.",
			"assign_condition": "docstatus == 0",
			"close_condition": "docstatus == 1",
			"rule": "Based on Process Task",
			"due_date_based_on": "posting_date",
			"assignment_days": [{"day": "Monday"}],
			"users": [],
		}
	).insert()


class TestLoanSeniorAccountant(FrappeTestCase):
	def test_the_field_definition(self):
		fields = get_loan_custom_fields()["Loan"]
		self.assertEqual(len(fields), 1)
		field = fields[0]
		self.assertEqual(field["label"], "Senior Accountant")
		self.assertEqual(field["fieldname"], "custom_senior_accountant")
		self.assertEqual(field["fieldtype"], "Link")
		self.assertEqual(field["options"], "User")
		self.assertEqual(field["insert_after"], "applicant")
		self.assertEqual(field["read_only"], 1)
		self.assertEqual(field["no_copy"], 1)

	def test_a_new_site_installs_the_field(self):
		self.assertIn("Loan", get_custom_fields())

	def test_the_patch_removes_the_rule_and_creates_the_field(self):
		make_rule()
		self.assertTrue(frappe.db.exists("Assignment Rule", RULE))

		execute()

		self.assertFalse(frappe.db.exists("Assignment Rule", RULE))
		self.assertTrue(frappe.db.exists("Custom Field", FIELD))
		field = frappe.get_doc("Custom Field", FIELD)
		self.assertEqual(field.fieldtype, "Link")
		self.assertEqual(field.options, "User")
		self.assertEqual(field.read_only, 1)
		self.assertEqual(field.no_copy, 1)
		self.assertEqual(field.insert_after, "applicant")

	def test_the_patch_can_run_twice(self):
		make_rule()
		execute()
		execute()

		self.assertFalse(frappe.db.exists("Assignment Rule", RULE))
		self.assertEqual(
			frappe.db.count("Custom Field", {"dt": "Loan", "fieldname": "custom_senior_accountant"}),
			1,
		)

	def test_the_patch_runs_on_a_site_that_never_had_the_rule(self):
		if frappe.db.exists("Assignment Rule", RULE):
			frappe.delete_doc("Assignment Rule", RULE)

		execute()

		self.assertFalse(frappe.db.exists("Assignment Rule", RULE))
		self.assertEqual(
			frappe.db.count("Custom Field", {"dt": "Loan", "fieldname": "custom_senior_accountant"}),
			1,
		)

	def test_the_patch_keeps_the_process_task(self):
		tasks = frappe.get_all("Process Task", filters={"task": "Action Loan Booking"}, pluck="name")

		execute()

		for task in tasks:
			self.assertTrue(frappe.db.exists("Process Task", task))
