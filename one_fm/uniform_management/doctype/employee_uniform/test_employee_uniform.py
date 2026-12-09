# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and Contributors
# See license.txt
from __future__ import unicode_literals

import importlib
import unittest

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
