# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""set_employee_name must not fail when the Employee fourth Arabic name field is absent (WI-005824)."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.hiring.utils import set_employee_name
from one_fm.patches.v15_0 import add_employee_fourth_name_fields


class _Doc:
	"""Minimal stand-in for an Employee whose meta lacks some fields: missing ones raise AttributeError."""

	employment_type = "Part-time"
	job_applicant = None

	def __init__(self, **values):
		self._values = values
		self.__dict__.update(values)

	def get(self, key, default=None):
		return self._values.get(key, default)


def _unwrapped():
	return getattr(set_employee_name, "__wrapped__", set_employee_name)


class TestEmployeeFourthNameInArabic(FrappeTestCase):
	def test_missing_fourth_name_field_is_skipped(self):
		doc = _Doc(
			one_fm_first_name_in_arabic="أ",
			one_fm_second_name_in_arabic="ب",
			one_fm_third_name_in_arabic="ج",
			one_fm_last_name_in_arabic="هـ",
		)
		self.assertFalse(hasattr(doc, "one_fm_fourth_name_in_arabic"))
		_unwrapped()(doc, method=None)
		self.assertEqual(doc.employee_name_in_arabic, "أ ب ج هـ")

	def test_all_present_parts_are_joined_in_order(self):
		doc = _Doc(
			one_fm_first_name_in_arabic="أ",
			one_fm_second_name_in_arabic="ب",
			one_fm_third_name_in_arabic="ج",
			one_fm_fourth_name_in_arabic="د",
			one_fm_last_name_in_arabic="هـ",
		)
		_unwrapped()(doc, method=None)
		self.assertEqual(doc.employee_name_in_arabic, "أ ب ج د هـ")

	def test_empty_parts_are_left_out(self):
		doc = _Doc(one_fm_first_name_in_arabic="أ", one_fm_fourth_name_in_arabic="", one_fm_last_name_in_arabic="هـ")
		_unwrapped()(doc, method=None)
		self.assertEqual(doc.employee_name_in_arabic, "أ هـ")

	def test_patch_creates_only_the_two_fourth_name_fields(self):
		with patch.object(add_employee_fourth_name_fields, "create_custom_fields") as create:
			add_employee_fourth_name_fields.execute()
		fields = create.call_args.args[0]["Employee"]
		self.assertEqual(
			sorted(f["fieldname"] for f in fields), ["one_fm_fourth_name", "one_fm_fourth_name_in_arabic"]
		)

	def test_employee_meta_has_the_fourth_name_in_arabic_field(self):
		self.assertTrue(frappe.get_meta("Employee").has_field("one_fm_fourth_name_in_arabic"))
