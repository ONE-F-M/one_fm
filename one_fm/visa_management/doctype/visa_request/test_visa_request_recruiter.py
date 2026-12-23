# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""The Recruiter field on Visa Request."""

import frappe
from frappe.tests.utils import FrappeTestCase


class TestRecruiterField(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.meta = frappe.get_meta("Visa Request")
		cls.field = cls.meta.get_field("recruiter")

	def test_the_field_is_a_link_to_user(self):
		self.assertIsNotNone(self.field, "Visa Request has no recruiter field")
		self.assertEqual(self.field.fieldtype, "Link")
		self.assertEqual(self.field.options, "User")
		self.assertEqual(self.field.label, "Recruiter")

	def test_the_field_follows_grd_operator(self):
		fieldnames = [df.fieldname for df in self.meta.fields]
		self.assertIn("recruiter", fieldnames)
		self.assertEqual(
			fieldnames.index("recruiter"), fieldnames.index("grd_operator") + 1
		)

	def test_the_field_is_mandatory_only_in_draft(self):
		self.assertIsNotNone(self.field, "Visa Request has no recruiter field")
		self.assertEqual(
			self.field.mandatory_depends_on, 'eval:doc.workflow_state=="Draft"'
		)
		self.assertEqual(self.field.reqd, 0)
