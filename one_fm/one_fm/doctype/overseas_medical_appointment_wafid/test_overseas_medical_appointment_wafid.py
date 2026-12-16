# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""Overseas Medical Appointment WAFID has no controller logic. The map "Overseas Medical Appointment WAFID
Lifecycle - v3" runs the map scripts below; the DocType Event site scripts "WAFID v3 - Sync CCP Tracker"
(Before Save) and "WAFID v3 - Refresh CCP Live Plan" (After Save) replace the controller. The bodies are
mirrored here; test_site_scripts_match_this_file catches a site copy that has drifted. Tests that need the
site scripts skip on a site where they are missing."""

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

DOCTYPE = "Overseas Medical Appointment WAFID"
CHECK_STAGE = "WAFID v3 - Check Stage"
SET_UNFIT = "WAFID v3 - Set CCP Medically Unfit"
SYNC_SCRIPT = "WAFID v3 - Sync CCP Tracker"
REFRESH_SCRIPT = "WAFID v3 - Refresh CCP Live Plan"

SCRIPTS = {
	CHECK_STAGE: """# Reads the WAFID record and tells the map where it is. Runs after every save of the form.
FINAL = ("Fit", "Unfit", "Medical failed and Proceeded to Remedical")
status = doc.get("status") or "Yet to apply"

booking_missing = []
if doc.get("appointment_status") != "Booked":
    booking_missing.append("Appointment Status (Booked)")
if not doc.get("appointment_date"):
    booking_missing.append("Appointment Date")
if not doc.get("appointment_slip"):
    booking_missing.append("Appointment Slip")

result_missing = []
if status not in FINAL:
    result_missing.append("Status (Fit, Unfit or Medical failed and Proceeded to Remedical)")
if not doc.get("wafid_medical_report"):
    result_missing.append("WAFID Medical Report")

# Only the task's Save button gets a message; a plain form save just moves the map on.
if task_data.get("action") == "Save":
    missing = booking_missing if (booking_missing and status not in FINAL) else result_missing
    if missing:
        frappe.msgprint("Please fill: " + ", ".join(missing), title="WAFID Details Missing", indicator="orange")
result["action"] = ""

result["booking_done"] = not booking_missing
result["result_recorded"] = not result_missing
result["wafid_status"] = status
""",
	SET_UNFIT: """# Set the linked Candidate Country Process to "Medically unfit" (WAFID result Unfit).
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
            "Info", "Status set to " + NEW_STATUS + " by Overseas Medical Appointment WAFID " + str(doc.name)
        )
        result["ccp_status_updated"] = True
""",
	SYNC_SCRIPT: """# Site Server Script (not part of the map). Type DocType Event, reference doctype Overseas Medical Appointment WAFID, event Before Save. Copied from BA (2026-11-10 16:43:43.432466).
# Replaces the WAFID controller validate() (update_tracker_status): copies the booking and the
# result onto the Candidate Country Process tracker rows on every save.
# A booked appointment with a date moves a WAFID that is still "Yet to apply" to "In process" (was the form script).
if doc.appointment_status == "Booked" and doc.appointment_date and doc.status == "Yet to apply":
    doc.status = "In process"

ccp = doc.candidate_country_process
DETAILS = "Candidate Country Process Details"

if ccp:
    # 1. Medical appointment row
    rows = frappe.get_all(DETAILS, filters={"parent": ccp, "process_name": "Medical appointment"}, pluck="name", limit=1)
    if rows:
        frappe.db.set_value(
            DETAILS, rows[0],
            {"status": doc.appointment_status or "Not Booked", "actual_date": doc.appointment_date},
            update_modified=True,
        )

    # 2. Medical Result row
    rows = frappe.get_all(DETAILS, filters={"parent": ccp, "process_name": "Medical Result"}, pluck="name", limit=1)
    if rows:
        frappe.db.set_value(
            DETAILS, rows[0],
            {"status": doc.status or "Yet to apply", "actual_date": doc.result_date},
            update_modified=True,
        )

    # 3. Fit means no Remedical: skip its rows that are still Pending (never one already under way)
    if doc.status == "Fit":
        rows = frappe.get_all(
            DETAILS,
            filters={"parent": ccp, "process_name": ["in", ["Remedical appointment", "Remedical results"]], "status": "Pending"},
            pluck="name",
        )
        for row in rows:
            frappe.db.set_value(DETAILS, row, "status", "Skipped", update_modified=True)
""",
	REFRESH_SCRIPT: """# Site Server Script (not part of the map). Type DocType Event, reference doctype Overseas Medical Appointment WAFID, event After Save. Copied from BA (2026-11-10 16:43:43.692722).
# Replaces the WAFID controller on_update(): once the result is final, save the Candidate Country
# Process so it recalculates its live plan and creates the next step's record.
FINAL = ("Fit", "Unfit", "Medical failed and Proceeded to Remedical")
ccp = doc.candidate_country_process

if ccp and doc.status in FINAL:
    try:
        frappe.get_doc("Candidate Country Process", ccp).save()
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


def tracker_rows(ccp):
	return {
		row.process_name: row
		for row in frappe.get_all(
			"Candidate Country Process Details",
			filters={"parent": ccp.name},
			fields=["process_name", "status", "actual_date"],
		)
	}


class TestWAFIDController(FrappeTestCase):
	def test_controller_has_no_lifecycle_hooks(self):
		from one_fm.one_fm.doctype.overseas_medical_appointment_wafid.overseas_medical_appointment_wafid import (
			OverseasMedicalAppointmentWAFID,
		)

		for method in ("validate", "update_tracker_status", "on_update"):
			self.assertNotIn(
				method, vars(OverseasMedicalAppointmentWAFID), f"{method} moved to the site scripts"
			)


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestMapScripts(FrappeTestCase):
	def test_check_stage_asks_for_what_is_missing(self):
		doc = frappe._dict(name="OMAW-TEST", appointment_status="Booked", status="In process")
		with patch("frappe.msgprint") as msgprint:
			result = run(CHECK_STAGE, doc, action="Save")
		self.assertEqual(
			result,
			{"action": "", "booking_done": False, "result_recorded": False, "wafid_status": "In process"},
		)
		self.assertIn("Appointment Date", msgprint.call_args.args[0])

		booked = frappe._dict(doc, appointment_date="2026-10-20", appointment_slip="/files/slip.pdf")
		with patch("frappe.msgprint") as msgprint:
			result = run(CHECK_STAGE, frappe._dict(booked, status="Fit", wafid_medical_report="/files/r.pdf"))
		self.assertTrue(result["booking_done"])
		self.assertTrue(result["result_recorded"])
		msgprint.assert_not_called()

	def test_unfit_closes_an_open_tracker_and_leaves_a_closed_one(self):
		open_ccp = make_ccp("_Test WAFID Unfit Open")
		result = run(SET_UNFIT, frappe._dict(name="OMAW-TEST", candidate_country_process=open_ccp.name))
		self.assertTrue(result["ccp_status_updated"])
		self.assertEqual(
			frappe.db.get_value("Candidate Country Process", open_ccp.name, "status"), "Medically unfit"
		)

		joined = make_ccp("_Test WAFID Unfit Joined", status="Joined")
		result = run(SET_UNFIT, frappe._dict(name="OMAW-TEST", candidate_country_process=joined.name))
		self.assertFalse(result["ccp_status_updated"])
		self.assertEqual(frappe.db.get_value("Candidate Country Process", joined.name, "status"), "Joined")


class TestWAFIDSiteScripts(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for name in (SYNC_SCRIPT, REFRESH_SCRIPT):
			if not frappe.db.exists("Server Script", {"name": name, "disabled": 0}):
				raise unittest.SkipTest(f"Server Script {name} is not on this site")

	def setUp(self):
		# DocType Event scripts only run where server scripts are enabled.
		server_scripts = patch("frappe.utils.safe_exec.is_safe_exec_enabled", return_value=True)
		server_scripts.start()
		self.addCleanup(server_scripts.stop)

	def test_booked_with_a_date_writes_the_rows_and_moves_to_in_process(self):
		ccp = make_ccp(
			"_Test WAFID Script Rows",
			[
				{"process_name": "Medical appointment", "duration_in_days": 1, "status": "Not Booked"},
				{"process_name": "Medical Result", "duration_in_days": 10, "status": "Yet to apply"},
			],
		)

		wafid = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"candidate_country_process": ccp.name,
				"appointment_status": "Booked",
				"appointment_date": "2026-10-20",
			}
		).insert()

		self.assertEqual(wafid.status, "In process")
		rows = tracker_rows(ccp)
		self.assertEqual(rows["Medical appointment"].status, "Booked")
		self.assertEqual(str(rows["Medical appointment"].actual_date), "2026-10-20")
		self.assertEqual(rows["Medical Result"].status, "In process")

	def test_fit_skips_the_pending_remedical_rows(self):
		ccp = make_ccp(
			"_Test WAFID Fit",
			[
				{"process_name": "Medical Result", "duration_in_days": 10, "status": "Yet to apply"},
				{"process_name": "Remedical appointment", "duration_in_days": 1, "status": "Pending"},
				{"process_name": "Remedical results", "duration_in_days": 10, "status": "Pending"},
			],
		)

		frappe.get_doc({"doctype": DOCTYPE, "candidate_country_process": ccp.name, "status": "Fit"}).insert()

		rows = tracker_rows(ccp)
		self.assertEqual(rows["Medical Result"].status, "Fit")
		self.assertEqual(rows["Remedical appointment"].status, "Skipped")
		self.assertEqual(rows["Remedical results"].status, "Skipped")

	def test_proceeded_to_remedical_makes_the_tracker_create_one_remedical(self):
		failed = "Medical failed and Proceeded to Remedical"
		ccp = make_ccp(
			"_Test WAFID Remedical",
			[
				{
					"process_name": "Medical Result",
					"duration_in_days": 10,
					"status": "Yet to apply",
					"reference_complete_status_value": failed,
				},
				{
					"process_name": "Remedical appointment",
					"duration_in_days": 1,
					"before_task": "Medical Result",
					"status": "Pending",
					"reference_type": "Overseas Remedical",
				},
			],
		)
		wafid = frappe.get_doc(
			{"doctype": DOCTYPE, "candidate_country_process": ccp.name, "status": "In process"}
		).insert()

		wafid.status = failed
		wafid.save()
		wafid.save()

		self.assertEqual(frappe.db.count("Overseas Remedical", {"candidate_country_process": ccp.name}), 1)
