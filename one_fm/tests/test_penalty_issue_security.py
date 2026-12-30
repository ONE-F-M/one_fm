# Copyright (c) 2026, ONE FM and contributors
# See license.txt

import json
from contextlib import suppress
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime

from one_fm.api import tasks
from one_fm.api.mobile import legal as mobile_legal
from one_fm.api.v1 import legal as v1_legal
from one_fm.api.v2 import legal as v2_legal
from one_fm.api.v2.test_penalty_issuance import ISSUER, OUTSIDER, PENALTY_TYPE, _make_user, _setup_fixtures
from one_fm.legal.doctype.penalty_issuance.test_penalty_issuance import make_penalty_issuance
from one_fm.operations.doctype.mom_followup.mom_followup import mom_followup_penalty

NO_EMPLOYEE = "pi-no-employee@example.com"
SUBMIT = "one_fm.legal.doctype.penalty_issuance.penalty_issuance.submit_through_process"


class TestPenaltyIssueSecurity(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		_setup_fixtures(cls)
		_make_user(NO_EMPLOYEE, ["Penalty Issuer"])

	def setUp(self):
		frappe.local.response = frappe._dict()

	def _legacy_calls(self, name="../../evil.txt", photo="aGVsbG8=", **detail):
		"""Each legacy endpoint with one employee and one photo."""
		common = {
			"penalty_category": "Accomodation",
			"issuing_location": "Camp",
			"penalty_location": "Camp gate",
			"company_damage": 0,
			"customer_property_damage": 0,
			"asset_damage": 0,
			"other_damages": 0,
		}
		occurred = str(add_to_date(now_datetime(), hours=-1))
		row = {"penalty_type": PENALTY_TYPE, "attachment_name": name, "attachments": photo, **detail}
		old = {
			**common,
			"issuing_time": occurred,
			"penalty_occurence_time": occurred,
			"penalty_details": json.dumps([row]),
		}
		names = json.dumps([self.target.name])
		return [
			(v1_legal.issue_penalty, {**old, "penalty_employees": names}),
			(v2_legal.issue_penalty, {**old, "penalty_employees": names}),
			(mobile_legal.issue_penalty, {**old, "penalty_employees": json.dumps([{"employee_id": self.target.name}])}),
			(
				v1_legal.new_issue_penalty,
				{
					**common,
					"penalty_occurrence_time": occurred,
					"penalty_employees": [self.target.name],
					"penalty_issuance_details": [PENALTY_TYPE],
					"penalty_files": [{"attachment_name": name, "attachments": photo}],
				},
			),
		]

	def _run(self, method, *args, **kwargs):
		"""The issuance the call created, or None."""
		before = set(frappe.get_all("Penalty Issuance", pluck="name"))
		method(*args, **kwargs)
		created = set(frappe.get_all("Penalty Issuance", pluck="name")) - before
		return frappe.get_doc("Penalty Issuance", created.pop()) if created else None

	def _button_args(self):
		shift = frappe.db.get_value("Operations Shift", {"site": ["is", "set"]})
		if not shift:
			self.skipTest("no Operations Shift")
		frappe.db.set_value("Penalty Type", PENALTY_TYPE, "penalty_code", "PI-TEST")
		return (self.target.name, now_datetime(), "PI-TEST", shift, OUTSIDER, "Camp")

	def test_a_user_without_permission_is_refused_and_nothing_is_written(self):
		counts = [frappe.db.count("Penalty Issuance"), frappe.db.count("File")]
		with self.set_user(OUTSIDER):
			for method, kwargs in self._legacy_calls():
				self.assertRaises(frappe.PermissionError, method, **kwargs)
			self.assertRaises(
				frappe.PermissionError, tasks.issue_penalty, self.target.name, now_datetime(), "1", None, ISSUER, "Camp"
			)
		self.assertEqual([frappe.db.count("Penalty Issuance"), frappe.db.count("File")], counts)

	def test_a_supervisor_issues_with_a_private_file(self):
		for method, kwargs in self._legacy_calls():
			with self.subTest(method=f"{method.__module__}.{method.__name__}"), self.set_user(ISSUER):
				doc = self._run(method, **kwargs)
				self.assertTrue(doc, frappe.local.response)
				self.assertEqual(doc.issuing_employee, self.issuer_employee.name)
				files = frappe.get_all(
					"File",
					filters={"attached_to_doctype": doc.doctype, "attached_to_name": doc.name},
					fields=["file_url", "is_private"],
				)
				self.assertEqual([file.is_private for file in files], [1])
				self.assertTrue(files[0].file_url.startswith("/private/files/"), files[0].file_url)
				self.assertEqual(files[0].file_url.count("/"), 3, files[0].file_url)
				# new_issue_penalty attaches to the issuance, not to a row.
				if method is not v1_legal.new_issue_penalty:
					self.assertEqual(doc.penalty_issuance_details[0].attachments, files[0].file_url)

	def test_a_client_url_and_penalty_values_are_ignored(self):
		with self.set_user(ISSUER):
			calls = self._legacy_calls(name="", photo="/private/files/someone-else.pdf", deduction=500)
			for method, kwargs in calls[:3]:
				doc = self._run(method, **kwargs)
				self.assertTrue(doc, frappe.local.response)
				self.assertFalse(doc.penalty_issuance_details[0].attachments)
				self.assertFalse(doc.penalty_issuance_details[0].deduction)

	def test_a_bad_photo_leaves_no_issuance(self):
		# The Error Log insert starts a site process that is unrelated to penalties.
		with patch("frappe.log_error"), self.set_user(ISSUER):
			for method, kwargs in self._legacy_calls(photo="a"):
				before = frappe.db.count("Penalty Issuance")
				# The mobile endpoint's error reporter raises AttributeError on an exception object.
				with suppress(AttributeError):
					method(**kwargs)
				self.assertEqual(frappe.db.count("Penalty Issuance"), before)

	def test_a_supervisor_without_an_employee_is_refused(self):
		with self.set_user(NO_EMPLOYEE):
			issuance = make_penalty_issuance(issuing_employee=self.target.name)
			self.assertRaises(frappe.ValidationError, issuance.insert)

	def test_the_issuer_of_a_draft_cannot_be_changed(self):
		with self.set_user(ISSUER):
			doc = make_penalty_issuance().insert()
			doc.reload()
			doc.issuing_employee = self.target.name
			self.assertRaises(frappe.ValidationError, doc.save)

	def test_the_button_ignores_the_issuer_in_the_request(self):
		args = self._button_args()
		with patch(SUBMIT), self.set_user(ISSUER):
			doc = self._run(tasks.issue_penalty, *args)
		self.assertEqual(doc.issuing_employee, self.issuer_employee.name)

	def test_the_followup_path_needs_no_create_permission(self):
		args = self._button_args()
		with patch(SUBMIT), self.set_user(OUTSIDER):
			self.assertTrue(self._run(tasks.create_penalty, *args))

	def test_the_followup_job_is_not_callable_over_the_web(self):
		self.assertNotIn(mom_followup_penalty, frappe.whitelisted)
