import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.magic_link.magic_link import create_magic_link, get_encrypted_magic_link
from one_fm.templates.pages import applicant_docs, career_history

GUEST_WRITES_WITHOUT_LINK = (
	"one_fm.templates.pages.applicant_docs.update_job_applicant",
	"one_fm.templates.pages.applicant_docs.save_as_draft",
	"one_fm.templates.pages.applicant_docs.update_application_function",
	"one_fm.templates.pages.applicant_docs.get_civil_id_text",
	"one_fm.templates.pages.applicant_docs.get_passport_text",
	"one_fm.templates.pages.career_history.create_career_history_from_portal",
)


class TestApplicantPortalLinks(FrappeTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		self.addCleanup(setattr, frappe.flags, "redirect_location", frappe.flags.redirect_location)
		self.addCleanup(frappe.set_user, "Administrator")
		for patcher in (patch.object(frappe, "log_error"), patch.object(frappe, "enqueue")):
			patcher.start()
			self.addCleanup(patcher.stop)

		self.applicant = self._make_applicant("Own")
		self.other = self._make_applicant("Other")
		_, self.career_link = self._make_link("Career History")
		_, self.documents_link = self._make_link("Job Applicant")
		frappe.set_user("Guest")

	def test_career_history_is_refused_without_its_live_link(self):
		expired_name, expired = self._make_link("Career History")
		frappe.db.set_value("Magic Link", expired_name, "expired", 1)
		for reason, link in {
			"missing": None,
			"wrong": "not-a-link",
			"expired": expired,
			"other purpose": self.documents_link,
		}.items():
			with self.subTest(reason=reason):
				with self.assertRaises(frappe.PermissionError):
					self._submit_career_history(link)
				with self.assertRaises(frappe.PermissionError):
					self._open(career_history, link)
		self.assertFalse(frappe.db.exists("Career History", {"job_applicant": self.applicant}))

	def test_applicant_can_open_and_submit_career_history_once(self):
		for candidate_type, references in (("Fresher", 0), ("Experienced", 1)):
			with self.subTest(candidate_type=candidate_type):
				applicant = self._make_applicant(candidate_type)
				link_name, link = self._make_link("Career History", applicant)
				documents_link_name = self._make_link("Job Applicant", applicant)[0]
				self.assertEqual(self._open(career_history, link).job_applicant.name, applicant)
				self._submit_career_history(link, candidate_type, applicant)
				self.assertEqual(
					frappe.db.get_value("Career History", {"job_applicant": applicant}, "candidate_type"), candidate_type
				)
				self.assertEqual(frappe.db.count("Best Reference", {"job_applicant": applicant}), references)
				self.assertEqual(frappe.db.get_value("Magic Link", link_name, "expired"), 1)
				self.assertEqual(frappe.db.get_value("Magic Link", documents_link_name, "expired"), 0)
				with self.assertRaises(frappe.PermissionError):
					self._submit_career_history(link, candidate_type, applicant)

	def test_career_history_reaches_only_the_applicant_of_the_link(self):
		self._submit_career_history(self.career_link, job_applicant=self.other)
		self.assertFalse(frappe.db.exists("Career History", {"job_applicant": self.other}))
		self.assertTrue(frappe.db.exists("Career History", {"job_applicant": self.applicant}))

	def test_documents_page_sends_a_live_link_to_the_form(self):
		with self.assertRaises(frappe.Redirect):
			self._open(applicant_docs, self.documents_link)
		target = urlparse(frappe.flags.redirect_location)
		self.assertEqual(target.path, "/magic_link")
		self.assertEqual(parse_qs(target.query), {"magic_link": [self.documents_link]})

	def test_documents_page_refuses_other_links(self):
		for link in (None, "not-a-link", self.career_link):
			with self.subTest(link=link):
				with self.assertRaises(frappe.PermissionError):
					self._open(applicant_docs, link)

	def test_guest_cannot_call_writes_that_take_no_link(self):
		for path in GUEST_WRITES_WITHOUT_LINK:
			with self.subTest(path=path):
				module, name = path.rsplit(".", 1)
				method = getattr(frappe.get_module(module), name, None)
				self.assertFalse(method in frappe.guest_methods)

	def _open(self, page, link):
		frappe.local.form_dict = frappe._dict(magic_link=link)
		context = frappe._dict()
		page.get_context(context)
		return context

	def _submit_career_history(self, link, candidate_type="Fresher", job_applicant=None):
		history = {"expType": candidate_type, "company_name": "Test Company", "job_title": "Guard"}
		return frappe.call(
			career_history.create_recruitment_documents,
			magic_link=link,
			job_applicant=job_applicant or self.applicant,
			career_history_details=json.dumps([{**history, "start_date": "2020-01-01"}]),
			best_references=json.dumps([{"best_boss_name": "Test Boss"}]),
			interest_reason="Test",
			rank_and_factors="[]",
		)

	def _make_link(self, link_for, applicant=None):
		name = create_magic_link("Job Applicant", applicant or self.applicant, link_for)
		return name, get_encrypted_magic_link(name)

	def _make_applicant(self, first_name):
		applicant = frappe.new_doc("Job Applicant")
		applicant.update({
			"name": f"TEST-PL-{frappe.generate_hash(length=10)}",
			"applicant_name": f"{first_name} Applicant",
			"one_fm_first_name": first_name,
			"one_fm_last_name": "Applicant",
			"status": "Open",
		})
		applicant.db_insert()
		return applicant.name
