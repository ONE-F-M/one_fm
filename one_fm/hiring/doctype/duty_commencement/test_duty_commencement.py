# -*- coding: utf-8 -*-
# Copyright (c) 2021, ONE FM and Contributors
# See license.txt
from __future__ import unicode_literals

import unittest

from one_fm.hiring.doctype.duty_commencement.duty_commencement import DutyCommencement


class TestDutyCommencement(unittest.TestCase):
	def test_lifecycle_hooks_moved_to_the_process_map_are_gone(self):
		# WI-005148: these now live in the Duty Commencement Lifecycle process map.
		for name in ("after_insert", "on_update", "validate_submit", "validate_workflow", "on_cancel"):
			self.assertNotIn(name, vars(DutyCommencement), name)

	def test_calculated_field_helpers_and_trash_stay(self):
		for name in (
			"translate_fields",
			"sync_employee_from_onboarding",
			"validate",
			"update_salary_details_from_job_offer",
			"set_progress",
			"on_trash",
		):
			self.assertIn(name, vars(DutyCommencement), name)

	def test_auto_checkin_candidate_stays_until_its_caller_is_removed(self):
		# onboard_employee.update_duty_commencement still calls it; WI-005146 removes that call.
		self.assertIn("auto_checkin_candidate", vars(DutyCommencement))
