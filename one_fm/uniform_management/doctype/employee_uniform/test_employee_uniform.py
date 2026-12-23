# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and Contributors
# See license.txt
from __future__ import unicode_literals

import importlib
import unittest
from types import SimpleNamespace

from frappe.tests.utils import FrappeTestCase

from one_fm import hooks

REMOVED_JOB = "notify_gsd_and_employee_before_uniform_expiry"
EMPLOYEE_UNIFORM_MODULE = "one_fm.uniform_management.doctype.employee_uniform.employee_uniform"
REMOVED_METHODS = (
	"validate",
	"on_submit",
	"onboard_employee_update",
	"validate_handover_form",
	"validate_items",
	"validate_issue",
	"validate_issued_no_of_items",
	"calculate_amount_pay_back",
)
REMOVED_FUNCTIONS = (
	"make_stock_entry",
	"update_rfm_issued_quantities",
	"calculate_rfm_status",
	"get_issued_item_quantity",
)
KEPT_FUNCTIONS = (
	"get_project_uniform_details",
	"get_items_to_return",
	"get_issued_items_not_returned",
	"issued_items_not_returned",
	"get_item_types",
	"create_quality_feedbacks",
)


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
	"""Issue and Return logic now lives in the Processa maps; the controller holds none of it."""

	def test_process_methods_not_defined_on_controller(self):
		module = importlib.import_module(EMPLOYEE_UNIFORM_MODULE)
		for name in REMOVED_METHODS:
			with self.subTest(method=name):
				self.assertNotIn(name, vars(module.EmployeeUniform))

	def test_process_functions_removed_from_module(self):
		module = importlib.import_module(EMPLOYEE_UNIFORM_MODULE)
		for name in REMOVED_FUNCTIONS:
			with self.subTest(function=name):
				self.assertFalse(hasattr(module, name))

	def test_process_imports_removed_from_module(self):
		module = importlib.import_module(EMPLOYEE_UNIFORM_MODULE)
		self.assertFalse(hasattr(module, "today"))
		self.assertFalse(hasattr(module, "get_mapped_doc"))

	def test_lookup_functions_still_defined(self):
		module = importlib.import_module(EMPLOYEE_UNIFORM_MODULE)
		self.assertIn("set_uniform_details", vars(module.EmployeeUniform))
		for name in KEPT_FUNCTIONS:
			with self.subTest(function=name):
				self.assertTrue(callable(getattr(module, name)))

	def test_before_insert_sets_naming_series(self):
		module = importlib.import_module(EMPLOYEE_UNIFORM_MODULE)
		for doc_type, series in (("Return", "EUR-.YYYY.-"), ("Issue", "EUI-.YYYY.-")):
			with self.subTest(type=doc_type):
				doc = SimpleNamespace(type=doc_type, employee="EMP-0001", employee_id=None)
				module.EmployeeUniform.before_insert(doc)
				self.assertEqual(doc.naming_series, series)

	def test_return_validators_removed(self):
		module = importlib.import_module(EMPLOYEE_UNIFORM_MODULE)
		self.assertFalse(hasattr(module.EmployeeUniform, "validate_return"))
		self.assertFalse(hasattr(module.EmployeeUniform, "validate_item_return_before_expiry"))
