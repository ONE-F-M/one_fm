# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and Contributors
# See license.txt
from __future__ import unicode_literals

import importlib
import unittest
from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm import hooks

REMOVED_JOB = "notify_gsd_and_employee_before_uniform_expiry"
EMPLOYEE_UNIFORM_MODULE = "one_fm.uniform_management.doctype.employee_uniform.employee_uniform"


class TestEmployeeUniform(unittest.TestCase):
	def test_expiry_reminder_job_not_in_scheduler_events(self):
		for frequency, entries in hooks.scheduler_events.items():
			# str() also covers cron-style values, which are dicts of lists
			self.assertNotIn(
				REMOVED_JOB,
				str(entries),
				"{0} still schedules the removed uniform expiry job".format(frequency),
			)

	def test_expiry_reminder_function_removed_from_module(self):
		module = importlib.import_module(EMPLOYEE_UNIFORM_MODULE)
		self.assertFalse(hasattr(module, REMOVED_JOB))

	def test_on_cancel_not_defined_on_controller(self):
		module = importlib.import_module(EMPLOYEE_UNIFORM_MODULE)
		self.assertNotIn("on_cancel", vars(module.EmployeeUniform))

	def test_cancel_stock_entry_removed_from_controller(self):
		module = importlib.import_module(EMPLOYEE_UNIFORM_MODULE)
		self.assertFalse(hasattr(module.EmployeeUniform, "cancel_stock_entry"))


class TestEmployeeUniformReturnLogicRemoved(FrappeTestCase):
	"""Return logic now lives in the Processa map; the controller only handles Issue."""

	def make_doc(self, doc_type, quantity=2, rate=10, **kwargs):
		doc = frappe.new_doc("Employee Uniform")
		doc.type = doc_type
		for key, value in kwargs.items():
			doc.set(key, value)
		doc.append(
			"uniforms",
			{
				"item": "Test Uniform Item",
				"quantity": quantity,
				"rate": rate,
				"expire_on": kwargs.get("item_expire_on"),
			},
		)
		return doc

	def test_validate_return_without_reason_does_not_raise(self):
		doc = self.make_doc("Return")
		doc.validate()

	def test_validate_return_item_expired_before_expiry_does_not_raise(self):
		doc = self.make_doc(
			"Return", reason_for_return="Item Expired", returned_on="2024-01-01", item_expire_on="2024-06-01"
		)
		doc.validate()

	def test_validate_return_keeps_pay_back(self):
		doc = self.make_doc("Return", pay_back_to_company=25)
		doc.validate()
		self.assertEqual(doc.pay_back_to_company, 25)

	def test_validate_issue_sets_pay_back(self):
		doc = self.make_doc("Issue", quantity=2, rate=10)
		doc.validate()
		self.assertEqual(doc.pay_back_to_company, 20)

	def test_on_submit_return_does_nothing(self):
		doc = self.make_doc("Return", status="Draft", returned_on="2024-01-01")
		with (
			mock.patch(EMPLOYEE_UNIFORM_MODULE + ".make_stock_entry") as make_stock_entry,
			mock.patch.object(type(doc), "validate_handover_form") as validate_handover_form,
		):
			doc.on_submit()
		make_stock_entry.assert_not_called()
		validate_handover_form.assert_not_called()
		self.assertEqual(doc.status, "Draft")
		self.assertEqual(str(doc.returned_on), "2024-01-01")

	def test_on_submit_issue_without_handover_form_raises(self):
		doc = self.make_doc("Issue")
		with mock.patch(EMPLOYEE_UNIFORM_MODULE + ".make_stock_entry") as make_stock_entry:
			with self.assertRaises(frappe.ValidationError) as ctx:
				doc.on_submit()
		self.assertIn("Attach Signed copy of Uniform Handover Form to Submit.!", str(ctx.exception))
		make_stock_entry.assert_not_called()

	def test_return_validators_removed(self):
		module = importlib.import_module(EMPLOYEE_UNIFORM_MODULE)
		self.assertFalse(hasattr(module.EmployeeUniform, "validate_return"))
		self.assertFalse(hasattr(module.EmployeeUniform, "validate_item_return_before_expiry"))
