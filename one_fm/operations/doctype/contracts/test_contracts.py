# -*- coding: utf-8 -*-
# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
from __future__ import unicode_literals

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate, add_days, nowdate, add_months
from unittest.mock import patch
from one_fm.operations.doctype.contracts.contracts import (
	send_contract_reminders,
	set_contract_active,
)

class TestContracts(FrappeTestCase):
	"""Test Suite for Contracts DocType, focusing on contract reminders grouping logic."""

	def setUp(self):
		"""
		Preparation Phase:
		1. Set user to Administrator.
		2. Clean up data from previous test runs.
		3. Setup common master data (e.g. ONEFM General Setting).
		"""
		frappe.set_user("Administrator")

		# Clean up older test data
		frappe.db.delete("Contracts", {"name": ("like", "TEST-CONTRACT-%")})
		frappe.db.delete("Contracts", {"name": ("like", "TEST-CLIENT-%")})
		frappe.db.delete("Customer", {"name": ("like", "TEST-CLIENT-%")})
		frappe.db.delete("Project", {"name": ("like", "Test Project%")})

		# Create Test Customers and Projects
		for i in [1, 2]:
			if not frappe.db.exists("Customer", f"TEST-CLIENT-{i}"):
				frappe.get_doc({
					"doctype": "Customer",
					"customer_name": f"TEST-CLIENT-{i}",
					"customer_name_in_arabic": f"TEST-CLIENT-{i}",
					"customer_group": "Commercial",
					"territory": "All Territories"
				}).insert(ignore_permissions=True)

			project_name = "Test Project Alpha" if i == 1 else "Test Project Beta"
			if not frappe.db.exists("Project", project_name):
				frappe.get_doc({
					"doctype": "Project",
					"project_name": project_name
				}).insert(ignore_permissions=True)

		# Clear existing notify users if any to avoid test interference
		settings = frappe.get_doc("ONEFM General Setting")
		settings.set("notify_contract_expiry_users", [])

		# Create test users if they don't exist
		for email in ["test_notify1@example.com", "test_notify2@example.com"]:
			if not frappe.db.exists("User", email):
				user = frappe.get_doc({
					"doctype": "User",
					"email": email,
					"first_name": "Test Notify",
					"send_welcome_email": 0
				}).insert(ignore_permissions=True)

			settings.append("notify_contract_expiry_users", {"user": email})

		settings.save(ignore_permissions=True)

	def tearDown(self):
		"""
		Reset Phase:
		1. Clean up transactional records.
		2. Restore common master data to default.
		"""
		frappe.db.delete("Contracts", {"name": ("like", "TEST-CONTRACT-%")})
		frappe.db.delete("Contracts", {"name": ("like", "TEST-CLIENT-%")})
		frappe.db.delete("Customer", {"name": ("like", "TEST-CLIENT-%")})
		frappe.db.delete("Project", {"name": ("like", "Test Project%")})

		frappe.db.sql("""
			DELETE FROM `tabAction User`
			WHERE parent = 'ONEFM General Setting' AND user IN ('test_notify1@example.com', 'test_notify2@example.com')
		""")

		frappe.set_user("Administrator")
		frappe.db.rollback()

	def _make_active_contract(self, suffix="1"):
		"""Helper: create a contract and set it directly to Active state."""
		client = f"TEST-CLIENT-{suffix}"
		project = "Test Project Alpha" if suffix == "1" else "Test Project Beta"
		contract = frappe.get_doc({
			"doctype": "Contracts",
			"client": client,
			"project": project,
			"start_date": add_days(nowdate(), -60),
			"end_date": add_months(getdate(), 6),
			"workflow_state": "Draft",
		}).insert(ignore_permissions=True)
		contract.db_set("workflow_state", "Active")
		frappe.db.commit()
		return contract

	# ------------------------------------------------------------------
	# Test: send_contract_reminders — one separate email per expiring contract
	# ------------------------------------------------------------------
	@patch('one_fm.operations.doctype.contracts.contracts.sendemail')
	def test_send_contract_reminders_separate_email_per_contract(self, mock_sendemail):
		"""
		Verifies that multiple contracts sharing the same internal notification date
		each generate a separate, individual email (NOT grouped into a single email),
		sent to the configurable Action Users in ONEFM General Setting.
		"""

		contract1 = frappe.get_doc({
			"doctype": "Contracts",
			"contract": "TEST-CONTRACT-001",
			"client": "TEST-CLIENT-1",
			"project": "Test Project Alpha",
			"start_date": add_days(nowdate(), -60),
			"end_date": add_months(getdate(), 4),  # 3 (decision period) + 1 (notification) = 4 months
			"contract_end_internal_notification": 1,
			"contract_termination_decision_period": 3,
			"workflow_state": "Draft"
		}).insert(ignore_permissions=True)
		contract1.db_set("workflow_state", "Active")

		contract2 = frappe.get_doc({
			"doctype": "Contracts",
			"contract": "TEST-CONTRACT-002",
			"client": "TEST-CLIENT-2",
			"project": "Test Project Beta",
			"start_date": add_days(nowdate(), -120),
			"end_date": add_months(getdate(), 3),  # 1 (decision period) + 2 (notification) = 3 months
			"contract_end_internal_notification": 2,
			"contract_termination_decision_period": 1,
			"workflow_state": "Draft"
		}).insert(ignore_permissions=True)
		contract2.db_set("workflow_state", "Active")

		# Commit to ensure contracts are saved to database before the send_contract_reminders query
		frappe.db.commit()

		# Action: Trigger the scheduled event
		send_contract_reminders(is_scheduled_event=False)

		# Verify: one separate email per expiring contract (NOT grouped)
		self.assertEqual(
			mock_sendemail.call_count, 2,
			"sendemail should be called once per expiring contract — no grouping."
		)

		# Index each call by the emailed contract name (appended to the subject)
		calls_by_contract = {}
		for call in mock_sendemail.call_args_list:
			kwargs = call[1]
			subject = kwargs.get("subject", "")
			# Subject keeps the current structure, with the contract id appended
			self.assertTrue(
				subject.startswith("Contract Internal Notification Period for Expiring Contracts"),
				"Subject must keep the current structure."
			)
			if contract1.name in subject:
				calls_by_contract["contract1"] = kwargs
			elif contract2.name in subject:
				calls_by_contract["contract2"] = kwargs

		self.assertIn("contract1", calls_by_contract, "Missing individual email for contract 1.")
		self.assertIn("contract2", calls_by_contract, "Missing individual email for contract 2.")

		action_users = {"test_notify1@example.com", "test_notify2@example.com"}
		for key, contract in (("contract1", contract1), ("contract2", contract2)):
			kwargs = calls_by_contract[key]

			# One action user is the primary recipient; the remaining users go to CC.
			# The production code derives users via set(), so which one is primary is
			# not deterministic — assert on membership rather than a fixed order.
			recipients = kwargs.get("recipients", [])
			self.assertEqual(len(recipients), 1, "Each email must have a single primary recipient.")
			recipient = recipients[0]
			self.assertIn(recipient, action_users, "Primary recipient must be a configured action user.")

			cc = kwargs.get("cc", [])
			# The other action user (not the primary recipient) must be CC'd
			self.assertIn(
				(action_users - {recipient}).pop(), cc,
				"The remaining action user must be in CC."
			)
			# Finance and Legal group mailboxes must always be CC'd (User Story)
			self.assertIn("finance@one-fm.com", cc, "Finance must be CC'd on contract reminders.")
			self.assertIn("legal@one-fm.com", cc, "Legal must be CC'd on contract reminders.")

			# The subject must carry this contract's id for individual tracking
			self.assertIn(contract.name, kwargs.get("subject", ""))

		# Each email must contain only its own contract's data — not the other's
		self.assertIn("TEST-CLIENT-1", calls_by_contract["contract1"].get("content", ""))
		self.assertNotIn("TEST-CLIENT-2", calls_by_contract["contract1"].get("content", ""))
		self.assertIn("TEST-CLIENT-2", calls_by_contract["contract2"].get("content", ""))
		self.assertNotIn("TEST-CLIENT-1", calls_by_contract["contract2"].get("content", ""))
