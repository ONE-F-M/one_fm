# Copyright (c) 2021, ONE FM and Contributors
# See license.txt
"""Employee ID lifecycle is driven by the Processa map "Employee ID Lifecycle - v1".

Its "Sync Employee ID to Onboarding" server script calls
one_fm.hiring.utils.update_onboarding_doc. These tests call that function the same way
the script does (the controller hooks that used to do it were removed).
"""
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.hiring.utils import update_onboarding_doc

ONBOARD_NAME = "ONB-TEST-EMPLOYEE-ID"
CARD_NAME = "EMP-ID-TEST-0001"


class FakeOnboardEmployee:
	"""Stands in for the Onboard Employee so no linked records are needed."""

	def __init__(self):
		self.values = {}
		self.saved = 0

	def set(self, key, value):
		self.values[key] = value

	def save(self, *args, **kwargs):
		self.saved += 1


class TestEmployeeID(FrappeTestCase):
	def setUp(self):
		self.onboarding = FakeOnboardEmployee()

	def _card(self, workflow_state, docstatus):
		card = frappe.new_doc("Employee ID")
		card.name = CARD_NAME
		card.onboard_employee = ONBOARD_NAME
		card.employee = "HR-EMP-TEST"
		card.workflow_state = workflow_state
		card.docstatus = docstatus
		# the Sync script sets the progress from the state; set_progress is the same mapping
		card.set_progress()
		return card

	def _sync(self, card, is_trash=False):
		with patch.object(frappe, "get_doc", return_value=self.onboarding) as get_doc:
			update_onboarding_doc(card, True) if is_trash else update_onboarding_doc(card)
		get_doc.assert_called_once_with("Onboard Employee", ONBOARD_NAME)

	def test_draft_sync(self):
		self._sync(self._card("Draft", 0))
		self.assertEqual(self.onboarding.values["employee_id"], CARD_NAME)
		self.assertEqual(self.onboarding.values["employee_id_status"], "Draft")
		self.assertEqual(self.onboarding.values["employee_id_progress"], 0)
		self.assertEqual(self.onboarding.saved, 1)

	def test_open_request_sync(self):
		self._sync(self._card("Open Request", 1))
		self.assertEqual(self.onboarding.values["employee_id_status"], "Open Request")
		self.assertEqual(self.onboarding.values["employee_id_docstatus"], 1)
		self.assertEqual(self.onboarding.values["employee_id_progress"], 20)

	def test_request_accepted_sync(self):
		self._sync(self._card("Request Accepted", 1))
		self.assertEqual(self.onboarding.values["employee_id_status"], "Request Accepted")
		self.assertEqual(self.onboarding.values["employee_id_progress"], 80)

	def test_cancel_clears_link_and_keeps_name(self):
		self._sync(self._card("Request Rejected", 2), is_trash=True)
		self.assertEqual(self.onboarding.values["employee_id"], "")
		self.assertEqual(self.onboarding.values["employee_id_name"], CARD_NAME)

	def test_validate_fills_qr_code_image_link(self):
		card = frappe.new_doc("Employee ID")
		card.employee = "HR-EMP-TEST"
		card.workflow_state = "Draft"
		card.validate()
		self.assertTrue(card.qr_code_image_link.startswith("data:image/png"))
