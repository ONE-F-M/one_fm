# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-006457 (HD 2001710): Bank Account on PACI offers company accounts only, and
Payment Date stays editable after submit.

Read off the DocType JSON rather than the live meta: the change reaches a site on
migrate, and this has to hold on the branch before anybody has run one.
"""

import json
import os

from frappe.tests.utils import FrappeTestCase

PACI_JSON = os.path.join(os.path.dirname(__file__), "paci.json")


def _field(fieldname):
	with open(PACI_JSON) as f:
		doctype = json.load(f)
	return next((d for d in doctype["fields"] if d["fieldname"] == fieldname), None)


class TestPACIBankAccountAndPaymentDate(FrappeTestCase):
	def test_bank_account_lists_only_company_accounts(self):
		field = _field("bank_account")
		self.assertIsNotNone(field)
		self.assertEqual(field["options"], "Bank Account")
		self.assertEqual(
			json.loads(field.get("link_filters") or "[]"),
			[["Bank Account", "is_company_account", "=", 1]],
		)

	def test_bank_account_stays_locked_after_submit(self):
		self.assertFalse(_field("bank_account").get("allow_on_submit"))

	def test_payment_date_is_editable_after_submit(self):
		field = _field("payment_date")
		self.assertIsNotNone(field)
		self.assertEqual(field["fieldtype"], "Datetime")
		self.assertEqual(field.get("allow_on_submit"), 1)
