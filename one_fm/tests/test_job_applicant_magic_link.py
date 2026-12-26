import base64
import glob
import os
import re
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.magic_link.magic_link import create_magic_link, get_encrypted_magic_link
from one_fm.www.job_applicant_magic_link import index

UPLOAD_NAME = "magic-link-test.png"


class TestJobApplicantMagicLink(FrappeTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(self._delete_uploads)
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		self.addCleanup(frappe.set_user, "Administrator")
		commit = patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)
		log_error = patch.object(frappe, "log_error")
		log_error.start()
		self.addCleanup(log_error.stop)

		self.applicant = self._make_applicant("Own")
		self.other = self._make_applicant("Other")
		self.link_name = create_magic_link("Job Applicant", self.applicant, "Job Applicant")
		self.link = get_encrypted_magic_link(self.link_name)
		frappe.set_user("Guest")

	def test_every_call_is_refused_without_a_live_applicant_link(self):
		frappe.set_user("Administrator")
		expired = create_magic_link("Job Applicant", self.applicant, "Job Applicant")
		frappe.db.set_value("Magic Link", expired, "expired", 1)
		career_history = create_magic_link("Job Applicant", self.applicant, "Career History")
		frappe.set_user("Guest")

		links = {
			"missing": None,
			"wrong": "not-a-link",
			"expired": get_encrypted_magic_link(expired),
			"other purpose": get_encrypted_magic_link(career_history),
		}
		for reason, link in links.items():
			for call in (self._save, self._upload, self._submit):
				with self.subTest(reason=reason, call=call.__name__):
					with self.assertRaises(frappe.PermissionError):
						call(link, self.applicant)
		self.assertEqual(self._value(self.applicant, "one_fm_university"), None)
		self.assertEqual(self._value(self.applicant, "custom_high_school_certificate"), None)

	def test_save_and_upload_reach_only_the_applicant_of_the_link(self):
		self._save(self.link, self.other)
		self._upload(self.link, self.other)
		self.assertEqual(self._value(self.other, "one_fm_university"), None)
		self.assertEqual(self._value(self.other, "custom_high_school_certificate"), None)
		self.assertEqual(self._value(self.applicant, "one_fm_university"), "Kuwait University")

	def test_submit_reaches_only_the_applicant_of_the_link(self):
		other_link = create_magic_link("Job Applicant", self.other, "Job Applicant")
		self._submit(self.link, self.other)
		self.assertEqual(frappe.db.get_value("Magic Link", other_link, "expired"), 0)
		self.assertEqual(frappe.db.get_value("Magic Link", self.link_name, "expired"), 1)

	def test_fields_outside_the_form_are_refused(self):
		for field in ("status", "one_fm_applicant_status", "applicant_name", "owner"):
			with self.subTest(field=field):
				before = self._value(self.applicant, field)
				with self.assertRaises(frappe.ValidationError):
					self._save(self.link, self.applicant, field, "Changed")
				self.assertEqual(self._value(self.applicant, field), before)

	def test_allowed_fields_match_the_form(self):
		path = frappe.get_app_path("one_fm", "..", "job_applicant_magic_link", "src", "pages", "Home.vue")
		with open(path) as source:
			form = re.sub(r"<!--.*?-->", "", source.read(), flags=re.S)
		inputs = [tag for tag in re.findall(r"<(?:input|select)\b[^>]*>", form) if "putField" in tag]
		shown = {re.search(r'\sname="(\w+)"', tag).group(1) for tag in inputs}
		self.assertEqual(set(index.FORM_FIELDS), shown)

	def test_applicant_can_fill_in_upload_and_submit(self):
		self.assertEqual(self._save(self.link, self.applicant, "one_fm_first_name", "sara"), {"msg": "success"})
		self.assertEqual(self._value(self.applicant, "one_fm_first_name"), "Sara")
		self.assertEqual(self._value(self.applicant, "applicant_name"), "Sara Applicant")

		uploaded = self._upload(self.link, self.applicant)
		self.assertEqual(uploaded.high_school_certificate, {"done": True})
		self.assertIn(UPLOAD_NAME, self._value(self.applicant, "custom_high_school_certificate"))

		self.assertIn("msg", self._submit(self.link, self.applicant))
		self.assertEqual(frappe.db.get_value("Magic Link", self.link_name, "expired"), 1)
		with self.assertRaises(frappe.PermissionError):
			self._save(self.link, self.applicant)

	def test_submit_expires_every_live_link_of_the_applicant(self):
		second = create_magic_link("Job Applicant", self.applicant, "Job Applicant")
		self._submit(self.link, self.applicant)
		self.assertEqual(frappe.db.get_value("Magic Link", self.link_name, "expired"), 1)
		self.assertEqual(frappe.db.get_value("Magic Link", second, "expired"), 1)

	def test_failed_submit_keeps_the_link_live(self):
		with patch.object(index, "select_applicant_on_magic_link_submit", side_effect=frappe.ValidationError("Missing")):
			self.assertEqual(self._submit(self.link, self.applicant), {"error": "Missing"})
		self.assertEqual(frappe.db.get_value("Magic Link", self.link_name, "expired"), 0)

	def test_form_opens_only_with_an_applicant_link(self):
		designation = frappe.get_all("Designation", limit=1, pluck="name")
		frappe.db.set_value("Job Applicant", self.applicant, "designation", designation[0])
		career_history = create_magic_link("Job Applicant", self.applicant, "Career History")
		self.assertEqual(self._call("get_magic_link", magic_link=self.link)["job_applicant"].name, self.applicant)
		self.assertEqual(self._call("get_magic_link", magic_link=get_encrypted_magic_link(career_history)), {})

	def _call(self, method, **params):
		params = {key: value for key, value in params.items() if value is not None}
		frappe.local.form_dict = frappe._dict(params)
		return frappe.call(getattr(index, method), **params)

	def _save(self, link, docname, field="one_fm_university", value="Kuwait University"):
		return self._call(
			"update_job_applicant",
			magic_link=link,
			doctype="Job Applicant",
			docname=docname,
			field=field,
			value=value,
		)

	def _upload(self, link, docname):
		return self._call(
			"upload_image",
			magic_link=link,
			reference_doctype="Job Applicant",
			reference_docname=docname,
			high_school_certificate_page={"name": UPLOAD_NAME, "data": base64.b64encode(b"test").decode()},
		)

	def _submit(self, link, docname):
		return self._call("submit_job_applicant", magic_link=link, job_applicant=docname)

	def _value(self, applicant, field):
		return frappe.db.get_value("Job Applicant", applicant, field)

	def _make_applicant(self, first_name):
		applicant = frappe.new_doc("Job Applicant")
		applicant.update({
			"name": f"TEST-ML-{frappe.generate_hash(length=10)}",
			"applicant_name": f"{first_name} Applicant",
			"one_fm_first_name": first_name,
			"one_fm_last_name": "Applicant",
			"status": "Open",
		})
		applicant.db_insert()
		return applicant.name

	def _delete_uploads(self):
		for path in glob.glob(frappe.get_site_path("public", "files", "**", f"*{UPLOAD_NAME}"), recursive=True):
			os.remove(path)
