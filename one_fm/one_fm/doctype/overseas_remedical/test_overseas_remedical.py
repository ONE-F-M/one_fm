# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""Overseas Remedical has no controller or form logic. The map "Overseas Remedical Lifecycle - v3" runs the
map scripts below; the DocType Event site scripts "Remedical v3 - Validate" (Before Save) and "Remedical v3 -
Update CCP" (After Save) and the Client Script "Overseas Remedical v3 - Form" replace the controller and the
form JS. The bodies are mirrored here; test_site_scripts_match_this_file catches a site copy that has drifted.
Tests that need the site scripts skip on a site where they are missing."""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.candidate_country_process.test_candidate_country_process import (
	make_agency_country_process,
	make_ccp_doc,
)
from one_fm.one_fm.doctype.candidate_country_process.test_candidate_country_process_processa_rules import (
	patch_ccp_rules,
)

DOCTYPE = "Overseas Remedical"
CHECK_STAGE = "Remedical v3 - Check Stage"
SET_UNFIT = "Remedical v3 - Set CCP Medically Unfit"
VALIDATE_SCRIPT = "Remedical v3 - Validate"
UPDATE_CCP_SCRIPT = "Remedical v3 - Update CCP"

SCRIPTS = {
	CHECK_STAGE: """# Reads the Overseas Remedical and tells the map where it is. Runs after every save of the form.
status = doc.get("status") or "Yet to apply"
booked = doc.get("appointment_status") == "Booked"
final = status in ("Fit", "Unfit", "Skipped")

# Only the task's Save button gets a message; a plain form save just moves the map on.
if task_data.get("action") == "Save" and not final:
    if not booked:
        frappe.msgprint("Set Appointment Status to Booked (with the Appointment Date and Slip) and save.",
                        title="Remedical Appointment Not Booked", indicator="orange")
    else:
        frappe.msgprint("Set Status to Fit, Unfit or Skipped (with the Result Date and Remedical Report) and save.",
                        title="Remedical Result Not Recorded", indicator="orange")
result["action"] = ""

result["booking_done"] = booked
result["result_recorded"] = final
result["remedical_status"] = status
""",
	SET_UNFIT: """# Set the linked Candidate Country Process to "Medically unfit" (Overseas Remedical result Unfit).
# A CCP that is already Joined or closed by another failure is left as it is.
NEW_STATUS = "Medically unfit"
CLOSED = ("Joined", "Medically unfit", "PCC Failed", "Tasreeh Cancelled", "Visa Issuance Blocker", "Visa Cancelled", "Candidate Dropped Offer", "Country Ban", "Did Not Arrive")

ccp = doc.get("candidate_country_process")
result["ccp_status_updated"] = False

if ccp and frappe.db.exists("Candidate Country Process", ccp):
    current = frappe.db.get_value("Candidate Country Process", ccp, "status")
    if current not in CLOSED:
        frappe.db.set_value("Candidate Country Process", ccp, "status", NEW_STATUS)
        frappe.get_doc("Candidate Country Process", ccp).add_comment(
            "Info", "Status set to " + NEW_STATUS + " by Overseas Remedical " + str(doc.name)
        )
        result["ccp_status_updated"] = True
""",
	VALIDATE_SCRIPT: """# Site Server Script (not part of the map). Type DocType Event, reference doctype Overseas Remedical, event Before Save. Copied from BA (2026-11-18 12:53:47.720835).
# Replaces the Overseas Remedical controller validate() (update_tracker_status): copies the appointment and the
# result onto the Candidate Country Process tracker rows on every save.
ccp = doc.candidate_country_process
DETAILS = "Candidate Country Process Details"

if ccp:
    # 1. Remedical appointment row
    rows = frappe.get_all(DETAILS, filters={"parent": ccp, "process_name": "Remedical appointment"}, pluck="name", limit=1)
    if rows:
        frappe.db.set_value(
            DETAILS, rows[0],
            {"status": doc.appointment_status or "Pending", "actual_date": doc.appointment_date},
            update_modified=True,
        )
    # 2. Remedical results row
    rows = frappe.get_all(DETAILS, filters={"parent": ccp, "process_name": "Remedical results"}, pluck="name", limit=1)
    if rows:
        frappe.db.set_value(
            DETAILS, rows[0],
            {"status": doc.status or "Pending", "actual_date": doc.result_date},
            update_modified=True,
        )
""",
	UPDATE_CCP_SCRIPT: """# Site Server Script (not part of the map). Type DocType Event, reference doctype Overseas Remedical, event After Save. Copied from BA (2026-11-18 12:53:48.104961).
# Replaces the Overseas Remedical controller on_update(): once the result is Fit, Unfit or Skipped, save the CCP so
# it recalculates its live plan and creates the next record.
CCP = "Candidate Country Process"
ccp = doc.candidate_country_process

if ccp and doc.status in ("Fit", "Unfit", "Skipped"):
    try:
        frappe.get_doc(CCP, ccp).save()
    except Exception as e:
        frappe.log_error(
            title="CCP Recalculate Error",
            message="Failed to recalculate CCP live ETA for " + str(ccp) + ": " + str(e),
        )
""",
}


def setUpModule():
	global CCP_RULES
	CCP_RULES = patch_ccp_rules()
	CCP_RULES.start()


def tearDownModule():
	CCP_RULES.stop()


def run(script_name, doc, **task_data):
	"""Run a map script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": DOCTYPE,
		"context_docname": doc.get("name"),
	}
	exec(SCRIPTS[script_name], namespace)
	return result


def make_ccp(candidate_name, rows=None, status="In Process"):
	return (
		make_ccp_doc(rows or [])
		.update(
			{
				"agency_country_process": make_agency_country_process(),
				"candidate_name": candidate_name,
				"status": status,
			}
		)
		.insert()
	)


class TestOverseasRemedicalController(FrappeTestCase):
	def test_controller_has_no_lifecycle_hooks(self):
		from one_fm.one_fm.doctype.overseas_remedical.overseas_remedical import OverseasRemedical

		for method in ("validate", "update_tracker_status", "on_update"):
			self.assertNotIn(method, vars(OverseasRemedical), f"{method} moved to the site scripts")


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestMapScripts(FrappeTestCase):
	def test_check_stage_reports_booking_and_result(self):
		doc = frappe._dict(name="OREM-TEST", appointment_status="Booked", status="In process")
		with patch("frappe.msgprint") as msgprint:
			result = run(CHECK_STAGE, doc, action="Save")
		self.assertEqual(
			result,
			{"action": "", "booking_done": True, "result_recorded": False, "remedical_status": "In process"},
		)
		msgprint.assert_called_once()

		with patch("frappe.msgprint") as msgprint:
			result = run(CHECK_STAGE, frappe._dict(doc, status="Fit"))
		self.assertTrue(result["result_recorded"])
		msgprint.assert_not_called()

	def test_unfit_closes_an_open_tracker_and_leaves_a_closed_one(self):
		open_ccp = make_ccp("_Test Remedical Unfit Open")
		result = run(SET_UNFIT, frappe._dict(name="OREM-TEST", candidate_country_process=open_ccp.name))
		self.assertTrue(result["ccp_status_updated"])
		self.assertEqual(
			frappe.db.get_value("Candidate Country Process", open_ccp.name, "status"), "Medically unfit"
		)

		joined = make_ccp("_Test Remedical Unfit Joined", status="Joined")
		result = run(SET_UNFIT, frappe._dict(name="OREM-TEST", candidate_country_process=joined.name))
		self.assertFalse(result["ccp_status_updated"])
		self.assertEqual(frappe.db.get_value("Candidate Country Process", joined.name, "status"), "Joined")


class TestOverseasRemedicalSiteScripts(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for name in (VALIDATE_SCRIPT, UPDATE_CCP_SCRIPT):
			if not frappe.db.exists("Server Script", {"name": name, "disabled": 0}):
				raise unittest.SkipTest(f"Server Script {name} is not on this site")

	def setUp(self):
		# DocType Event scripts only run where server scripts are enabled.
		server_scripts = patch("frappe.utils.safe_exec.is_safe_exec_enabled", return_value=True)
		server_scripts.start()
		self.addCleanup(server_scripts.stop)

	def test_saving_writes_the_tracker_rows(self):
		ccp = make_ccp(
			"_Test Remedical Script Rows",
			[
				{"process_name": "Remedical appointment", "duration_in_days": 1, "status": "Pending"},
				{"process_name": "Remedical results", "duration_in_days": 10, "status": "Pending"},
			],
		)

		frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"candidate_country_process": ccp.name,
				"appointment_status": "Booked",
				"appointment_date": "2026-10-20",
				"status": "In process",
			}
		).insert()

		rows = {
			row.process_name: row
			for row in frappe.get_all(
				"Candidate Country Process Details",
				filters={"parent": ccp.name},
				fields=["process_name", "status", "actual_date"],
			)
		}
		self.assertEqual(rows["Remedical appointment"].status, "Booked")
		self.assertEqual(str(rows["Remedical appointment"].actual_date), "2026-10-20")
		self.assertEqual(rows["Remedical results"].status, "In process")

	def test_fit_makes_the_tracker_create_the_pcc_clearance(self):
		ccp = make_ccp(
			"_Test Remedical Fit",
			[
				{
					"process_name": "Remedical results",
					"duration_in_days": 10,
					"status": "Pending",
					"reference_complete_status_value": "Fit",
				},
				{
					"process_name": "PCC Appointment",
					"duration_in_days": 1,
					"before_task": "Remedical results",
					"status": "Pending",
					"reference_type": "PCC Clearance",
				},
			],
		)
		remedical = frappe.get_doc(
			{"doctype": DOCTYPE, "candidate_country_process": ccp.name, "status": "In process"}
		).insert()
		self.assertFalse(frappe.db.exists("PCC Clearance", {"candidate_country_process": ccp.name}))

		remedical.status = "Fit"
		remedical.save()

		self.assertEqual(frappe.db.count("PCC Clearance", {"candidate_country_process": ccp.name}), 1)
