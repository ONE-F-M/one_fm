import frappe
from frappe.tests.utils import FrappeTestCase


class TestLoanApplicationController(FrappeTestCase):
	def test_hooks_have_no_loan_application_override(self):
		overrides = frappe.get_hooks("override_doctype_class")
		self.assertNotIn("Loan Application", overrides)
		self.assertIn("Loan", overrides)

	def test_loan_application_controller_is_the_lending_class(self):
		controller = type(frappe.new_doc("Loan Application"))
		self.assertFalse(hasattr(controller, "create_loan_from_application"))
		self.assertFalse(hasattr(controller, "validate_employee_loan_eligibility"))
