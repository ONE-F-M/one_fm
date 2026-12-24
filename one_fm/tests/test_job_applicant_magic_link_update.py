from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.magic_link.magic_link import get_encrypted_magic_link
from one_fm.www.job_applicant_magic_link.index import update_job_applicant

APPLICANT = "JA-MAGIC-TEST-A"
OTHER_APPLICANT = "JA-MAGIC-TEST-B"


def make_magic_link(doctype, docname, expired=0):
	doc = frappe.get_doc(
		{
			"doctype": "Magic Link",
			"reference_doctype": doctype,
			"reference_docname": docname,
			"link_for": "Job Applicant",
			"expired": expired,
		}
	)
	doc.flags.ignore_links = True
	doc.insert(ignore_permissions=True)
	return get_encrypted_magic_link(doc.name)


class TestJobApplicantMagicLinkUpdate(FrappeTestCase):
	def setUp(self):
		self.original_form_dict = frappe.local.form_dict

	def tearDown(self):
		frappe.local.form_dict = self.original_form_dict

	def request(self, magic_link=None, doctype="Job Applicant", docname=APPLICANT, referer=None):
		form = {
			"doctype": doctype,
			"docname": docname,
			"field": "one_fm_passport_number",
			"value": "A1234567",
		}
		if magic_link:
			form["magic_link"] = magic_link
		frappe.local.form_dict = frappe._dict(form)

		with patch.object(frappe.db, "set_value") as set_value, patch(
			"frappe.get_request_header", return_value=referer
		):
			try:
				result = update_job_applicant()
			except frappe.PermissionError:
				return None, set_value
		return result, set_value

	def test_a_valid_link_saves_the_field_on_its_applicant(self):
		link = make_magic_link("Job Applicant", APPLICANT)
		result, set_value = self.request(magic_link=link)
		self.assertEqual(result, {"msg": "success"})
		set_value.assert_called_once_with("Job Applicant", APPLICANT, "one_fm_passport_number", "A1234567")

	def test_no_link_writes_nothing(self):
		result, set_value = self.request()
		self.assertIsNone(result)
		set_value.assert_not_called()

	def test_an_expired_link_writes_nothing(self):
		link = make_magic_link("Job Applicant", APPLICANT, expired=1)
		result, set_value = self.request(magic_link=link)
		self.assertIsNone(result)
		set_value.assert_not_called()

	def test_another_applicants_name_writes_nothing(self):
		link = make_magic_link("Job Applicant", APPLICANT)
		result, set_value = self.request(magic_link=link, docname=OTHER_APPLICANT)
		self.assertIsNone(result)
		set_value.assert_not_called()

	def test_another_doctype_writes_nothing(self):
		link = make_magic_link("Job Applicant", APPLICANT)
		result, set_value = self.request(magic_link=link, doctype="User", docname="Administrator")
		self.assertIsNone(result)
		set_value.assert_not_called()

	def test_a_link_issued_for_another_doctype_writes_nothing(self):
		link = make_magic_link("User", "Administrator")
		result, set_value = self.request(magic_link=link, doctype="User", docname="Administrator")
		self.assertIsNone(result)
		set_value.assert_not_called()

	def test_a_link_in_the_referer_address_saves(self):
		link = make_magic_link("Job Applicant", APPLICANT)
		referer = f"https://example.com/magic_link?magic_link={link}"
		result, set_value = self.request(referer=referer)
		self.assertEqual(result, {"msg": "success"})
		set_value.assert_called_once_with("Job Applicant", APPLICANT, "one_fm_passport_number", "A1234567")
