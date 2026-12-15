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
		self.assertEqual(fields["custom_source"]["options"], "\nManual\nAdditional Repayment")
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

	def test_the_form_script_is_loaded_for_loan_repayment(self):
		self.assertEqual(hooks.doctype_js["Loan Repayment"], "public/js/doctype_js/loan_repayment.js")

	def test_the_additional_repayment_is_left_as_a_marked_draft(self):
		repayment = MagicMock()
		repayment.name = "TEST-REPAYMENT"
		real_get_doc = frappe.get_doc
		created = []

		real_get_value = frappe.db.get_value

		def get_value(doctype, *args, **kwargs):
			if doctype in ("Loan", "Account"):
				return LOAN if doctype == "Loan" else ACCOUNT
			return real_get_value(doctype, *args, **kwargs)

		def get_repayment(*args, **kwargs):
			if args and isinstance(args[0], dict) and args[0].get("doctype") == "Loan Repayment":
				created.append(args[0])
				return repayment
			return real_get_doc(*args, **kwargs)

		with (
			patch.object(loan_override.frappe.db, "get_value", side_effect=get_value),
			patch.object(loan_override.frappe, "has_permission", return_value=True),
			patch.object(loan_override.frappe, "get_doc", side_effect=get_repayment),
			patch.object(loan_override.frappe.db, "commit"),
		):
			result = loan_override.create_additional_repayment(
				LOAN.name, frappe.utils.nowdate(), ACCOUNT.name, 25
			)

		self.assertEqual(result["status"], "success")
		self.assertEqual([doc["custom_source"] for doc in created], ["Additional Repayment"])
		repayment.insert.assert_called_once_with()
		repayment.submit.assert_not_called()
