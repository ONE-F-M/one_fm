# -*- coding: utf-8 -*-
# Copyright (c) 2021, ONE FM and Contributors
# See license.txt
from __future__ import unicode_literals

import frappe
import unittest

class TestLegalSettings(unittest.TestCase):
	def test_default_investigation_lead_user_field(self):
		field = frappe.get_meta("Legal Settings").get_field("default_investigation_lead_user")
		self.assertIsNotNone(field)
		self.assertEqual(field.fieldtype, "Link")
		self.assertEqual(field.options, "User")
		self.assertFalse(field.reqd)
