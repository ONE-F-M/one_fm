# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and Contributors
# See license.txt
from __future__ import unicode_literals

import frappe
from frappe.tests.utils import FrappeTestCase

MESSAGE = "Country Code must start with + followed by digits."

class TestCountryCallingCode(FrappeTestCase):
	def make_doc(self, country_code):
		return frappe.get_doc({"doctype": "Country Calling Code", "country": "Kuwait", "country_code": country_code})

	def test_refuses_code_without_plus_sign(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_doc("44").validate()
		self.assertIn(MESSAGE, str(ctx.exception))

	def test_refuses_letters_after_plus_sign(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_doc("+abc").validate()
		self.assertIn(MESSAGE, str(ctx.exception))

	def test_refuses_plus_sign_without_digits(self):
		with self.assertRaises(frappe.ValidationError):
			self.make_doc("+").validate()

	def test_accepts_valid_code(self):
		self.make_doc("+965").validate()

	def test_accepts_code_with_space_as_in_list(self):
		self.make_doc("+ 345").validate()

	def test_insert_refuses_code_without_plus_sign(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_doc("44").insert()
		self.assertIn(MESSAGE, str(ctx.exception))
