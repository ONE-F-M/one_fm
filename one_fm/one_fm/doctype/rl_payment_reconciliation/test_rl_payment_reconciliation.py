# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0 import add_rl_payment_reconciliation_client_scripts

SCRIPTS = ("RL Reconciliation Download Attachments", "RL Reconciliation Mark as OK")


class TestRLPaymentReconciliation(FrappeTestCase):
	def test_name_follows_payment_date(self):
		doc = frappe.get_doc({"doctype": "RL Payment Reconciliation", "payment_date": "2026-01-05"}).insert()
		self.assertEqual(doc.name, "RL-2026-01-05")
		self.assertEqual(doc.reconciliation_status, "Pending")

	def test_payment_date_is_required(self):
		doc = frappe.get_doc({"doctype": "RL Payment Reconciliation"})
		self.assertRaises(frappe.MandatoryError, doc.insert)

	def test_child_rows_save(self):
		doc = frappe.get_doc(
			{
				"doctype": "RL Payment Reconciliation",
				"payment_date": "2026-01-06",
				"payments": [{"payment_type": "Residency", "amount": 10, "paid_via": "Cash"}],
				"account_totals": [{"paid_via": "Cash", "payment_count": 1, "account_total": 10}],
			}
		).insert()
		self.assertEqual(doc.payments[0].review_status, "Pending Review")
		self.assertEqual(doc.account_totals[0].account_total, 10)

	def test_patch_creates_the_client_scripts(self):
		frappe.db.delete("Client Script", {"name": ("in", SCRIPTS)})
		add_rl_payment_reconciliation_client_scripts.execute()
		add_rl_payment_reconciliation_client_scripts.execute()
		rows = frappe.get_all(
			"Client Script", filters={"name": ("in", SCRIPTS)}, fields=["dt", "enabled", "view"]
		)
		self.assertEqual(len(rows), 2)
		for row in rows:
			self.assertEqual((row.dt, row.enabled, row.view), ("RL Payment Reconciliation", 1, "Form"))
