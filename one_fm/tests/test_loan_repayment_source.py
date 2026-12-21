from unittest.mock import MagicMock, patch

import frappe
from frappe.modules.patch_handler import get_patches_from_app
from frappe.tests.utils import FrappeTestCase

import one_fm.overrides.loan as loan_override
from one_fm import hooks
from one_fm.custom.custom_field.loan_repayment import get_loan_repayment_custom_fields
from one_fm.patches.v15_0 import add_loan_repayment_source as patch_module
from one_fm.setup.custom_field import get_custom_fields

LOAN = frappe._dict(
	name="TEST-LOAN-SOURCE",
	applicant="TEST-EMPLOYEE",
	loan_product="TEST-PRODUCT",
	rate_of_interest=0,
	status="Disbursed",
	docstatus=1,
	loan_amount=100,
	total_payment=100,
)
ACCOUNT = frappe._dict(name="TEST-BANK-ACCOUNT")


class TestLoanRepaymentSource(FrappeTestCase):
	def test_the_field_definitions(self):
		fields = {field["fieldname"]: field for field in get_loan_repayment_custom_fields()["Loan Repayment"]}

		self.assertEqual(set(fields), {"workflow_state", "custom_source"})
		self.assertEqual(fields["workflow_state"]["options"], "Workflow State")
		self.assertEqual(fields["workflow_state"]["allow_on_submit"], 1)
		self.assertEqual(fields["custom_source"]["fieldtype"], "Select")
		self.assertEqual(fields["custom_source"]["options"], "\nAdditional Repayment")
		self.assertEqual(fields["custom_source"]["hidden"], 1)
		self.assertNotIn("default", fields["custom_source"])

	def test_a_new_site_installs_the_fields(self):
		self.assertIn("Loan Repayment", get_custom_fields())

	def test_the_patch_creates_the_fields_and_is_registered(self):
		# create_custom_fields commits, which would break the test rollback.
		with patch.object(patch_module, "create_custom_fields") as create_custom_fields:
			patch_module.execute()

		create_custom_fields.assert_called_once_with(get_loan_repayment_custom_fields())
		patches = [line.split()[0] for line in get_patches_from_app("one_fm")]
		self.assertIn("one_fm.patches.v15_0.add_loan_repayment_source", patches)

	def test_no_form_script_marks_a_repayment_made_by_hand(self):
		self.assertNotIn("Loan Repayment", hooks.doctype_js)

	def press_the_button(self, state_after_insert):
		repayment = MagicMock()
		repayment.name = "TEST-REPAYMENT"
		real_get_doc = frappe.get_doc
		real_get_value = frappe.db.get_value
		created = []
		stubbed = {"Loan": LOAN, "Account": ACCOUNT, "Loan Repayment": state_after_insert, "Error Log": None}

		def get_value(doctype, *args, **kwargs):
			if doctype in stubbed:
				return stubbed[doctype]
			return real_get_value(doctype, *args, **kwargs)

		def get_repayment(*args, **kwargs):
			values = args[0] if args else None
			if isinstance(values, dict):
				if values.get("doctype") == "Loan Repayment":
					created.append(values)
					return repayment
			return real_get_doc(*args, **kwargs)

		with (
			patch.object(loan_override.frappe.db, "get_value", side_effect=get_value),
			patch.object(loan_override.frappe, "has_permission", return_value=True),
			patch.object(loan_override.frappe, "get_doc", side_effect=get_repayment),
			patch.object(loan_override.frappe.db, "commit") as commit,
			patch.object(loan_override.frappe.db, "rollback") as rollback,
			patch.object(loan_override.frappe, "log_error"),
		):
			try:
				result = loan_override.create_additional_repayment(
					LOAN.name, frappe.utils.nowdate(), ACCOUNT.name, 25
				)
			except frappe.ValidationError as error:
				result = error
		return result, repayment, created, commit, rollback

	def test_the_additional_repayment_is_marked_and_left_to_the_map_to_submit(self):
		result, repayment, created, commit, rollback = self.press_the_button("Completed")

		self.assertEqual(result["status"], "success")
		self.assertEqual([doc["custom_source"] for doc in created], ["Additional Repayment"])
		repayment.insert.assert_called_once_with()
		repayment.submit.assert_not_called()
		commit.assert_called_once_with()
		rollback.assert_not_called()

	def test_nothing_is_saved_when_the_map_did_not_finish(self):
		for state in (None, "Submitted"):
			result, _repayment, _created, commit, rollback = self.press_the_button(state)

			self.assertIsInstance(result, frappe.ValidationError)
			self.assertIn("The repayment was not submitted and nothing was saved", str(result))
			commit.assert_not_called()
			rollback.assert_called_once_with()
