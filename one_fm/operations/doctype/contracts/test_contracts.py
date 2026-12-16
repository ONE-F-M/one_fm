# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Contracts lifecycle runs in Processa maps; the script tests are in test_contracts_processa_scripts.py."""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase


class TestStartContractRenewal(FrappeTestCase):
	def start(self, allowed=True, open_instance=False):
		from one_fm.operations.doctype.contracts.contracts import start_contract_renewal

		# frappe.only_for passes every role in tests, so its call is checked here.
		only_for = MagicMock(side_effect=None if allowed else frappe.PermissionError)
		with patch("frappe.only_for", only_for), patch("frappe.get_doc", return_value=MagicMock()), \
				patch("frappe.db.get_value", return_value="Contract Renewal Lifecycle - v1") as get_value, \
				patch("frappe.db.exists", return_value=open_instance), \
				patch("processa.api.instances.start_process", return_value={"name": "I-1"}) as start_process:
			start_contract_renewal("K", "2027-01-01", "2027-12-31", 1)
		only_for.assert_called_once_with(["Sales Manager", "Finance Manager"])
		return get_value, start_process

	def test_refused_without_sales_or_finance_manager(self):
		with self.assertRaises(frappe.PermissionError):
			self.start(allowed=False)

	def test_refused_while_an_instance_is_open(self):
		with self.assertRaises(frappe.ValidationError):
			self.start(open_instance=True)

	def test_starts_the_renewal_model_with_the_requested_dates(self):
		get_value, start_process = self.start()
		self.assertEqual(get_value.call_args.args[1]["process_id"], "contract_renewal_lifecycle_b905126e")
		model, doctype, name, data = start_process.call_args.args
		self.assertEqual((model, doctype, name), ("Contract Renewal Lifecycle - v1", "Contracts", "K"))
		self.assertEqual(frappe.parse_json(data), {
			"renewal_start_date": "2027-01-01", "renewal_end_date": "2027-12-31", "terms_changed": 1,
			"renewal_requested_by": frappe.session.user,
		})

	def test_the_renewal_and_reminder_code_left_python(self):
		from one_fm.operations.doctype.contracts import contracts

		for name in ("send_contract_reminders", "get_due_contracts", "set_contract_active", "get_contract_notification_cc"):
			self.assertFalse(hasattr(contracts, name), name)
