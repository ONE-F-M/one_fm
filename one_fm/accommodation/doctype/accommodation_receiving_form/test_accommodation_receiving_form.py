# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""The Accommodation Receiving Form definition and the Server Scripts its process runs.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

DOCTYPE = "Accommodation Receiving Form"
FETCH_SCRIPT = "Fetch Accommodation Receiving Form Lessor Data"
ASSET_CODES_SCRIPT = "Create Accommodation Receiving Form Asset Codes"

SCRIPTS = {
	FETCH_SCRIPT: """# Fills the Second Party (Lessor) section from the contract details on the linked Accommodation.
# The person is the Accommodation's primary point of contact; with none set, the owner (Personal)
# or the legal representative (Company). Only empty fields are filled, so a Retry or a value the
# user typed is never overwritten.
acc = frappe.db.get_value("Accommodation", doc.accommodation, [
	"ownership", "owner_type", "primary_point_of_contact", "authorization_document",
	"owner_first_name", "owner_middle_name", "owner_last_name", "owner_contact_1", "owner_contact_2",
	"owner_email_id", "owner_civil_id", "owner_civil_id_attach",
	"company_name", "company_contact",
	"authorization_first_name", "authorization_middle_name", "authorization_last_name",
	"authorization_contact_1", "authorization_contact_2", "authorization_email_id",
	"authorization_civil_id", "authorized_person_civil_id",
	"representative_name", "representative_phone", "representative_email",
	"representative_civil_id", "representative_civil_id_attach",
	"point_of_contact_first_name", "point_of_contact_middle_name", "point_of_contact_last_name",
	"point_of_contact_contact_1", "point_of_contact_contact_2", "point_of_contact_email_id",
	"point_of_contact_civl_id",
], as_dict=True) or {}

# form field order: first, middle, last, primary contact, secondary contact, email, civil id, civil id attach
targets = ["authorised_person_first_name", "authorised_person_middle_name", "authorised_person_last_name",
	"authorised_person_primary_contact", "authorised_person_secondary_contact", "authorised_person_email",
	"authorised_person_civil_id", "authorised_person_civil_id_attach"]
sources = {
	"Owner Personal": ["owner_first_name", "owner_middle_name", "owner_last_name", "owner_contact_1",
		"owner_contact_2", "owner_email_id", "owner_civil_id", "owner_civil_id_attach"],
	"Owner Company": ["company_name", None, None, "company_contact", None, "owner_email_id", "owner_civil_id", None],
	"Legal Authorized": ["authorization_first_name", "authorization_middle_name", "authorization_last_name",
		"authorization_contact_1", "authorization_contact_2", "authorization_email_id",
		"authorization_civil_id", "authorized_person_civil_id"],
	"Legal Representative": ["representative_name", None, None, "representative_phone", None,
		"representative_email", "representative_civil_id", "representative_civil_id_attach"],
	"Other": ["point_of_contact_first_name", "point_of_contact_middle_name", "point_of_contact_last_name",
		"point_of_contact_contact_1", "point_of_contact_contact_2", "point_of_contact_email_id",
		"point_of_contact_civl_id", None],
}

contact = acc.get("primary_point_of_contact")
if not contact:
	contact = "Legal Representative" if acc.get("owner_type") == "Company" else "Owner"
if contact == "Owner":
	contact = "Owner Company" if acc.get("owner_type") == "Company" else "Owner Personal"

updates = {}
if acc.get("ownership") == "Rental":
	for target, source in zip(targets, sources.get(contact, [])):
		if source and acc.get(source) and not doc.get(target):
			updates[target] = acc.get(source)
	if contact == "Legal Authorized" and acc.get("authorization_document") and not doc.get("authorization_letter_from_landlord"):
		updates["authorization_letter_from_landlord"] = acc.get("authorization_document")

if updates:
	frappe.db.set_value(doc.doctype, doc.name, updates)

result["lessor_contact"] = contact
result["lessor_fields_filled"] = len(updates)
""",
	ASSET_CODES_SCRIPT: """# Gives every received asset row a reference code: the form name and the row number, e.g. ARF-2026-00001-01.
# Rows that already have a code keep it, so a Retry changes nothing.
filled = 0
for row in doc.get("accommodation_assets") or []:
	if not row.reference_code:
		frappe.db.set_value("Accommodation Asset", row.name, "reference_code", "{0}-{1:02d}".format(doc.name, row.idx))
		filled += 1

result["asset_codes_created"] = filled
""",
}


def run(script_name, doc):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": {},
		"result": result,
		"context_doctype": DOCTYPE,
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	exec(SCRIPTS[script_name], namespace)
	return result


def form(**values):
	return frappe._dict(doctype=DOCTYPE, name="ARF-2026-00001", accommodation="ACC-TEST", **values)


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestTheDefinition(FrappeTestCase):
	def setUp(self):
		path = frappe.get_app_path("one_fm", "accommodation", "doctype", "accommodation_receiving_form", "accommodation_receiving_form.json")
		self.definition = json.loads(frappe.read_file(path))

	def test_workflow_state_is_the_last_field(self):
		self.assertEqual(self.definition["field_order"][-1], "workflow_state")
		field = next(f for f in self.definition["fields"] if f["fieldname"] == "workflow_state")
		self.assertEqual((field["fieldtype"], field["options"], field["label"]), ("Link", "Workflow State", "Workflow State"))
		for flag in ("hidden", "read_only", "no_copy", "allow_on_submit"):
			self.assertEqual(field.get(flag), 1, flag)

	def test_submit_without_cancel_or_amend(self):
		roles = {p["role"]: p for p in self.definition["permissions"]}
		for role in ("Accommodation User", "System Manager"):
			self.assertEqual(roles[role].get("submit"), 1, role)
		for permission in self.definition["permissions"]:
			self.assertFalse(permission.get("cancel"), permission["role"])
			self.assertFalse(permission.get("amend"), permission["role"])


LEGAL_AUTHORIZED = {
	"ownership": "Rental",
	"owner_type": "Personal",
	"primary_point_of_contact": "Legal Authorized",
	"authorization_document": "/files/letter.pdf",
	"authorization_first_name": "Salem",
	"authorization_middle_name": "Ali",
	"authorization_last_name": "Hamad",
	"authorization_contact_1": "55501234",
	"authorization_contact_2": "55505678",
	"authorization_email_id": "salem@example.com",
	"authorization_civil_id": "280010100001",
	"authorized_person_civil_id": "/files/civil-id.pdf",
}


class TestFetchLessorData(FrappeTestCase):
	def fetch(self, accommodation, doc):
		with patch("frappe.db.get_value", return_value=frappe._dict(accommodation)), patch("frappe.db.set_value") as set_value:
			result = run(FETCH_SCRIPT, doc)
		return result, set_value

	def test_legal_authorized_fills_the_contact_and_letter(self):
		result, set_value = self.fetch(LEGAL_AUTHORIZED, form())
		set_value.assert_called_once_with(DOCTYPE, "ARF-2026-00001", {
			"authorised_person_first_name": "Salem",
			"authorised_person_middle_name": "Ali",
			"authorised_person_last_name": "Hamad",
			"authorised_person_primary_contact": "55501234",
			"authorised_person_secondary_contact": "55505678",
			"authorised_person_email": "salem@example.com",
			"authorised_person_civil_id": "280010100001",
			"authorised_person_civil_id_attach": "/files/civil-id.pdf",
			"authorization_letter_from_landlord": "/files/letter.pdf",
		})
		self.assertEqual(result, {"lessor_contact": "Legal Authorized", "lessor_fields_filled": 9})

	def test_owned_by_one_fm_fills_nothing(self):
		result, set_value = self.fetch({**LEGAL_AUTHORIZED, "ownership": "Owned by ONE FM"}, form())
		set_value.assert_not_called()
		self.assertEqual(result["lessor_fields_filled"], 0)

	def test_a_value_already_typed_is_kept(self):
		_, set_value = self.fetch(LEGAL_AUTHORIZED, form(authorised_person_first_name="Typed by hand"))
		values = set_value.call_args.args[2]
		self.assertNotIn("authorised_person_first_name", values)
		self.assertEqual(values["authorised_person_last_name"], "Hamad")

	def test_a_second_run_changes_nothing(self):
		_, set_value = self.fetch(LEGAL_AUTHORIZED, form())
		_, second = self.fetch(LEGAL_AUTHORIZED, form(**set_value.call_args.args[2]))
		second.assert_not_called()

	def test_no_contact_falls_back_to_owner_or_representative(self):
		personal = {"ownership": "Rental", "owner_type": "Personal", "owner_first_name": "Owner"}
		result, set_value = self.fetch(personal, form())
		self.assertEqual(result["lessor_contact"], "Owner Personal")
		self.assertEqual(set_value.call_args.args[2], {"authorised_person_first_name": "Owner"})
		company = {"ownership": "Rental", "owner_type": "Company", "representative_name": "Rep"}
		result, set_value = self.fetch(company, form())
		self.assertEqual(result["lessor_contact"], "Legal Representative")
		self.assertEqual(set_value.call_args.args[2], {"authorised_person_first_name": "Rep"})


class TestCreateAssetCodes(FrappeTestCase):
	def codes(self, codes):
		rows = [frappe._dict(name=f"row-{i}", idx=i, reference_code=code) for i, code in enumerate(codes, 1)]
		with patch("frappe.db.set_value") as set_value:
			result = run(ASSET_CODES_SCRIPT, form(accommodation_assets=rows))
		return result, [c.args for c in set_value.call_args_list]

	def test_rows_without_a_code_get_form_name_plus_row_number(self):
		result, calls = self.codes(["", None])
		self.assertEqual(calls, [
			("Accommodation Asset", "row-1", "reference_code", "ARF-2026-00001-01"),
			("Accommodation Asset", "row-2", "reference_code", "ARF-2026-00001-02"),
		])
		self.assertEqual(result, {"asset_codes_created": 2})

	def test_a_row_that_has_a_code_keeps_it(self):
		_, calls = self.codes(["", "KEEP-7", ""])
		self.assertEqual([c[1] for c in calls], ["row-1", "row-3"])
		self.assertEqual(calls[1][3], "ARF-2026-00001-03")

	def test_a_second_run_changes_nothing(self):
		result, calls = self.codes(["ARF-2026-00001-01", "KEEP-7"])
		self.assertEqual(calls, [])
		self.assertEqual(result, {"asset_codes_created": 0})
