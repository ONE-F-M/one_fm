# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-003765: the Accommodation Receiving Form definition and its two server scripts.

The two Server Script bodies are kept in the repo under
corrected/WI-003765/scripts/ and are run here the way the engine runs them
(frappe.utils.safe_exec with `doc` in scope). When a script file is not in the repo
the tests that need it are skipped, never faked.
"""

import glob
import json
import os

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils.safe_exec import safe_exec

DOCTYPE = "Accommodation Receiving Form"
FETCH_SCRIPT = "Fetch Accommodation Receiving Form Lessor Data"
ASSET_CODES_SCRIPT = "Create Accommodation Receiving Form Asset Codes"

# The Authorised Person (lessor side) fields the fetch script may fill, and where on the
# Accommodation's primary point of contact each one comes from.
AUTHORISED_FIELDS = {
	"authorised_person_first_name": "point_of_contact_first_name",
	"authorised_person_middle_name": "point_of_contact_middle_name",
	"authorised_person_last_name": "point_of_contact_last_name",
	"authorised_person_primary_contact": "point_of_contact_contact_1",
	"authorised_person_secondary_contact": "point_of_contact_contact_2",
	"authorised_person_email": "point_of_contact_email_id",
}
LETTER_FIELD = "authorization_letter_from_landlord"
LETTER_VALUE = "/files/authorization-letter.pdf"


def _definition():
	return json.loads(
		frappe.read_file(
			frappe.get_app_path(
				"one_fm",
				"accommodation",
				"doctype",
				"accommodation_receiving_form",
				"accommodation_receiving_form.json",
			)
		)
	)


def _script_body(title):
	"""Return the body of the script saved in corrected/WI-003765/scripts/, or None."""
	repo_root = os.path.dirname(frappe.get_app_path("one_fm"))
	folder = os.path.join(repo_root, "corrected", "WI-003765", "scripts")
	for path in sorted(glob.glob(os.path.join(folder, "*"))):
		if os.path.isfile(path) and title.lower() in os.path.basename(path).lower():
			return frappe.read_file(path)
	return None


def _run(title, form):
	body = _script_body(title)
	if body is None:
		raise unittest_skip(title)
	safe_exec(body, None, {"doc": form})
	form.reload()


def unittest_skip(title):
	import unittest

	return unittest.SkipTest(
		f"corrected/WI-003765/scripts/ has no file for '{title}' in this repo"
	)


class TestTheDefinition(FrappeTestCase):
	def setUp(self):
		self.definition = _definition()

	def test_workflow_state_is_the_last_field_in_the_order(self):
		self.assertEqual(self.definition["field_order"][-1], "workflow_state")

	def test_workflow_state_is_a_hidden_link_that_survives_submit(self):
		field = next(f for f in self.definition["fields"] if f["fieldname"] == "workflow_state")
		self.assertEqual(field["fieldtype"], "Link")
		self.assertEqual(field["options"], "Workflow State")
		self.assertEqual(field["label"], "Workflow State")
		for flag in ("hidden", "read_only", "no_copy", "allow_on_submit"):
			self.assertEqual(field.get(flag), 1, flag)

	def test_accommodation_user_and_system_manager_can_submit(self):
		for permission in self.definition["permissions"]:
			if permission["role"] in ("Accommodation User", "System Manager"):
				self.assertEqual(permission.get("submit"), 1, permission["role"])

	def test_nobody_can_cancel_or_amend(self):
		for permission in self.definition["permissions"]:
			self.assertFalse(permission.get("cancel"), permission["role"])
			self.assertFalse(permission.get("amend"), permission["role"])

	def test_the_field_is_in_the_meta(self):
		self.assertTrue(frappe.get_meta(DOCTYPE).has_field("workflow_state"))


class TestFetchLessorData(FrappeTestCase):
	def _accommodation(self, **values):
		doc = frappe.get_doc(
			{
				"doctype": "Accommodation",
				"accommodation": "WI-003765 test accommodation",
				"status": "Active",
				"ownership": "Rental",
				"owner_type": "Personal",
				**values,
			}
		)
		doc.insert(ignore_permissions=True, ignore_mandatory=True, ignore_links=True)
		return doc

	def _legal_authorized(self):
		return self._accommodation(
			primary_point_of_contact="Legal Authorized",
			is_legal_authorization_available=1,
			authorization_document=LETTER_VALUE,
			point_of_contact_first_name="Salem",
			point_of_contact_middle_name="Ali",
			point_of_contact_last_name="Hamad",
			point_of_contact_contact_1="55501234",
			point_of_contact_contact_2="55505678",
			point_of_contact_email_id="salem@example.com",
		)

	def _form(self, accommodation, **values):
		form = frappe.get_doc({"doctype": DOCTYPE, "accommodation": accommodation.name, **values})
		form.insert(ignore_permissions=True, ignore_mandatory=True, ignore_links=True)
		return form

	def _snapshot(self, form):
		return {f: form.get(f) for f in [*AUTHORISED_FIELDS, LETTER_FIELD]}

	def test_legal_authorized_fills_the_authorisation_contact_and_letter(self):
		form = self._form(self._legal_authorized())
		_run(FETCH_SCRIPT, form)
		self.assertEqual(form.authorised_person_first_name, "Salem")
		self.assertEqual(form.authorised_person_last_name, "Hamad")
		self.assertEqual(form.authorised_person_primary_contact, "55501234")
		self.assertEqual(form.get(LETTER_FIELD), LETTER_VALUE)

	def test_owned_by_one_fm_fills_nothing(self):
		accommodation = self._accommodation(ownership="Owned by ONE FM", owner_type="")
		form = self._form(accommodation)
		before = self._snapshot(form)
		_run(FETCH_SCRIPT, form)
		self.assertEqual(self._snapshot(form), before)
		self.assertTrue(all(not value for value in before.values()))

	def test_a_value_already_typed_is_kept(self):
		form = self._form(
			self._legal_authorized(), authorised_person_first_name="Typed by hand"
		)
		_run(FETCH_SCRIPT, form)
		self.assertEqual(form.authorised_person_first_name, "Typed by hand")
		self.assertEqual(form.authorised_person_last_name, "Hamad")

	def test_a_second_run_changes_nothing(self):
		form = self._form(self._legal_authorized())
		_run(FETCH_SCRIPT, form)
		after_first = self._snapshot(form)
		_run(FETCH_SCRIPT, form)
		self.assertEqual(self._snapshot(form), after_first)


class TestCreateAssetCodes(FrappeTestCase):
	def _form(self, codes):
		form = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"accommodation_assets": [
					{"asset_item": "WI-003765 test item", "condition": "New", "reference_code": code}
					for code in codes
				],
			}
		)
		form.insert(ignore_permissions=True, ignore_mandatory=True, ignore_links=True)
		return form

	def _codes(self, form):
		return [row.reference_code or "" for row in form.accommodation_assets]

	def test_rows_without_a_code_get_form_name_plus_row_number(self):
		form = self._form(["", ""])
		_run(ASSET_CODES_SCRIPT, form)
		self.assertEqual(self._codes(form), [f"{form.name}-01", f"{form.name}-02"])

	def test_a_row_that_has_a_code_keeps_it(self):
		form = self._form(["", "KEEP-7", ""])
		_run(ASSET_CODES_SCRIPT, form)
		self.assertEqual(
			self._codes(form), [f"{form.name}-01", "KEEP-7", f"{form.name}-03"]
		)

	def test_a_second_run_changes_nothing(self):
		form = self._form(["", "KEEP-7"])
		_run(ASSET_CODES_SCRIPT, form)
		after_first = self._codes(form)
		_run(ASSET_CODES_SCRIPT, form)
		self.assertEqual(self._codes(form), after_first)
