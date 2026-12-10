# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""PCC Clearance has no controller logic. The map "PCC Clearance Lifecycle - final" runs the map script below,
and two DocType Event site scripts replace the controller: "PCC v3 - Validate" (Before Save) and
"PCC v3 - Update CCP" (After Save). The bodies are mirrored here; test_site_scripts_match_this_file catches a
site copy that has drifted. Tests that need the site scripts skip on a site where they are missing."""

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

DOCTYPE = "PCC Clearance"
CHECK_STAGE = "PCC v3 - Check Stage"
VALIDATE_SCRIPT = "PCC v3 - Validate"
UPDATE_CCP_SCRIPT = "PCC v3 - Update CCP"
MOVED_METHODS = (
	"validate",
	"auto_fetch_nationality",
	"update_tracker_status",
	"on_update",
	"update_ccp_outcome",
)

SCRIPTS = {
	CHECK_STAGE: """# Reads the PCC Clearance and tells the map where it is. Runs after every save of the form.
status = doc.get("status") or "Pending"
booked = doc.get("appointment_status") in ("Booked", "Completed")
final = status in ("Issued", "Rejected")

# Only the task's Save button gets a message; a plain form save just moves the map on.
if task_data.get("action") == "Save" and not final:
    if not booked:
        frappe.msgprint("Set Appointment Status to Booked (with the Application Date) and save.",
                        title="PCC Appointment Not Booked", indicator="orange")
    else:
        frappe.msgprint("Set Status to Issued or Rejected and save.", title="PCC Result Not Recorded", indicator="orange")
result["action"] = ""

result["booking_done"] = booked
result["result_recorded"] = final
result["pcc_status"] = status
""",
	VALIDATE_SCRIPT: """# Site Server Script (not part of the map). Type DocType Event, reference doctype PCC Clearance, event Before Save. Copied from BA (2026-11-15 16:40:22.043098).
# Replaces the PCC Clearance controller validate(): fills Nationality and copies the booking and the
# result onto the Candidate Country Process tracker rows on every save.
ccp = doc.candidate_country_process
DETAILS = "Candidate Country Process Details"

# auto_fetch_nationality: from the Job Applicant on the CCP
if ccp and not doc.nationality:
    job_applicant = frappe.db.get_value("Candidate Country Process", ccp, "job_applicant")
    if job_applicant:
        doc.nationality = frappe.db.get_value("Job Applicant", job_applicant, "one_fm_nationality")

# update_tracker_status
if ccp:
    rows = frappe.get_all(DETAILS, filters={"parent": ccp, "process_name": "PCC Appointment"}, pluck="name", limit=1)
    if rows:
        frappe.db.set_value(
            DETAILS, rows[0],
            {"status": doc.appointment_status or "Pending", "actual_date": doc.application_date},
            update_modified=True,
        )
    rows = frappe.get_all(DETAILS, filters={"parent": ccp, "process_name": "PCC Result"}, pluck="name", limit=1)
    if rows:
        frappe.db.set_value(
            DETAILS, rows[0],
            {"status": doc.status or "Pending", "actual_date": doc.clearance_date},
            update_modified=True,
        )
""",
	UPDATE_CCP_SCRIPT: """# Site Server Script (not part of the map). Type DocType Event, reference doctype PCC Clearance, event After Save. Copied from BA (2026-11-15 16:40:22.357172).
# Replaces the PCC Clearance controller on_update():
# 1. when the PCC status changes: a Completed visa cancellation sets the CCP to Visa Cancelled, a Rejected
#    latest PCC sets it to PCC Failed (only while the CCP is In Process or Arriving). With neither, a CCP that a
#    rejected PCC failed goes back to Arriving (arrival submitted) or In Process. One set to PCC Failed by hand stays.
# 2. once the result is Issued or Rejected, save the CCP so it recalculates its live plan and creates the next record.
CCP = "Candidate Country Process"
OPEN = ("In Process", "Arriving")
SUBMITTED = ("Pending Onboarding", "Onboarding Confirmed", "Pick Up Arranged", "Pending Support Departments")
ccp = doc.candidate_country_process

if ccp and doc.has_value_changed("status"):
    outcome = None

    linked = {"candidate_country_process": ccp}
    job_offer = frappe.db.get_value(CCP, ccp, "job_offer")
    if job_offer:
        linked["job_offer"] = job_offer
    visa_requests = frappe.get_all("Visa Request", or_filters=linked, pluck="name")
    if visa_requests and frappe.db.exists("DocType", "Visa Cancellation Request") and frappe.get_meta(
        "Visa Cancellation Request"
    ).has_field("workflow_state"):
        cancelled = frappe.get_all(
            "Visa Cancellation Request",
            filters=[["visa_request_id", "in", visa_requests], ["workflow_state", "=", "Completed"], ["docstatus", "!=", 2]],
            pluck="name",
            limit=1,
        )
        if cancelled:
            outcome = "Visa Cancelled"

    if not outcome:
        latest = frappe.get_all("PCC Clearance", filters={"candidate_country_process": ccp}, pluck="status",
                                order_by="creation desc", limit=1)
        if latest == ["Rejected"]:
            outcome = "PCC Failed"

    if outcome:
        if frappe.db.get_value(CCP, ccp, "status") in OPEN:
            frappe.db.set_value(CCP, ccp, "status", outcome)
    elif frappe.db.get_value(CCP, ccp, "status") == "PCC Failed":
        before = doc.get_doc_before_save()
        failed_by_a_pcc = (before and before.status == "Rejected") or frappe.db.exists(
            "PCC Clearance", {"candidate_country_process": ccp, "status": "Rejected", "name": ["!=", doc.name]}
        )
        if failed_by_a_pcc:
            arriving = frappe.db.exists(
                "Arrival and Deployment", {"candidate_country_process": ccp, "workflow_state": ["in", SUBMITTED]}
            )
            frappe.db.set_value(CCP, ccp, "status", "Arriving" if arriving else "In Process")

if ccp and doc.status in ("Issued", "Rejected"):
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


def require_site_scripts(*names):
	for name in names:
		if not frappe.db.exists("Server Script", {"name": name, "disabled": 0}):
			raise unittest.SkipTest(f"Server Script {name} is not on this site")


class SiteScriptTestCase(FrappeTestCase):
	"""Runs the DocType Event site scripts; they only run where server scripts are enabled."""

	site_scripts = (VALIDATE_SCRIPT, UPDATE_CCP_SCRIPT)

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		require_site_scripts(*cls.site_scripts)
		cls.agency_country_process = make_agency_country_process()

	def setUp(self):
		server_scripts = patch("frappe.utils.safe_exec.is_safe_exec_enabled", return_value=True)
		server_scripts.start()
		self.addCleanup(server_scripts.stop)

	def make_ccp(self, candidate_name, rows=None, status="In Process", **values):
		return (
			make_ccp_doc(rows or [])
			.update(
				{
					"agency_country_process": self.agency_country_process,
					"candidate_name": candidate_name,
					"status": status,
					**values,
				}
			)
			.insert()
		)


class TestPCCClearanceController(FrappeTestCase):
	def test_controller_has_no_lifecycle_hooks(self):
		from one_fm.one_fm.doctype.pcc_clearance.pcc_clearance import PCCClearance

		for method in MOVED_METHODS:
			self.assertNotIn(method, vars(PCCClearance), f"{method} moved to the site scripts")


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestCheckStage(FrappeTestCase):
	def test_reports_booking_and_result(self):
		doc = frappe._dict(name="PCC-TEST", appointment_status="Booked", status="Applied")
		with patch("frappe.msgprint") as msgprint:
			result = run(CHECK_STAGE, doc, action="Save")
		self.assertEqual(
			result, {"action": "", "booking_done": True, "result_recorded": False, "pcc_status": "Applied"}
		)
		msgprint.assert_called_once()

		with patch("frappe.msgprint") as msgprint:
			result = run(CHECK_STAGE, frappe._dict(doc, status="Rejected"))
		self.assertTrue(result["result_recorded"])
		msgprint.assert_not_called()


class TestPCCClearanceSiteScripts(SiteScriptTestCase):
	def test_saving_fills_the_nationality_and_writes_the_tracker_rows(self):
		nationality = frappe.db.get_value("Nationality", {}, "name")
		if not nationality:
			self.skipTest("No Nationality on this site")
		applicant = frappe.new_doc("Job Applicant")
		applicant.update(
			{"name": "_Test PCC Applicant", "applicant_name": "Test PCC", "one_fm_nationality": nationality}
		)
		applicant.db_insert()
		ccp = self.make_ccp(
			"_Test PCC Script Rows",
			[
				{"process_name": "PCC Appointment", "duration_in_days": 1, "status": "Pending"},
				{"process_name": "PCC Result", "duration_in_days": 25, "status": "Pending"},
			],
			job_applicant=applicant.name,
		)

		pcc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"candidate_country_process": ccp.name,
				"appointment_status": "Booked",
				"application_date": "2026-10-20",
				"status": "Applied",
			}
		).insert()

		self.assertEqual(pcc.nationality, nationality)
		rows = {
			row.process_name: row
			for row in frappe.get_all(
				"Candidate Country Process Details",
				filters={"parent": ccp.name},
				fields=["process_name", "status", "actual_date"],
			)
		}
		self.assertEqual(rows["PCC Appointment"].status, "Booked")
		self.assertEqual(str(rows["PCC Appointment"].actual_date), "2026-10-20")
		self.assertEqual(rows["PCC Result"].status, "Applied")

	def test_issued_makes_the_tracker_create_the_visa_stamping(self):
		ccp = self.make_ccp(
			"_Test PCC Issued",
			[
				{
					"process_name": "PCC Result",
					"duration_in_days": 25,
					"status": "Pending",
					"reference_complete_status_value": "Issued",
				},
				{
					"process_name": "Visa stamping appointment",
					"duration_in_days": 1,
					"before_task": "PCC Result",
					"status": "Pending",
					"reference_type": "Visa Stamping",
				},
			],
		)
		pcc = frappe.get_doc(
			{"doctype": DOCTYPE, "candidate_country_process": ccp.name, "status": "Applied"}
		).insert()
		self.assertFalse(frappe.db.exists("Visa Stamping", {"candidate_country_process": ccp.name}))

		pcc.status = "Issued"
		pcc.save()

		self.assertEqual(frappe.db.count("Visa Stamping", {"candidate_country_process": ccp.name}), 1)


class TestPCCOutcome(SiteScriptTestCase):
	"""The outcome of a PCC on its tracker, which "PCC v3 - Update CCP" applies after save."""

	site_scripts = (UPDATE_CCP_SCRIPT,)

	def make_pcc(self, ccp, status):
		return frappe.get_doc(
			{"doctype": DOCTYPE, "candidate_country_process": ccp.name, "status": status}
		).insert()

	def ccp_status(self, ccp):
		return frappe.db.get_value("Candidate Country Process", ccp.name, "status")

	def test_rejected_pcc_fails_the_candidate_and_a_corrected_one_puts_them_back(self):
		ccp = self.make_ccp("_Test Outcome PCC")
		pcc = self.make_pcc(ccp, "Applied")

		pcc.status = "Rejected"
		pcc.save()
		self.assertEqual(self.ccp_status(ccp), "PCC Failed")

		pcc.status = "Issued"
		pcc.save()
		self.assertEqual(self.ccp_status(ccp), "In Process")

	def test_a_new_pcc_after_a_rejected_one_puts_the_candidate_back(self):
		ccp = self.make_ccp("_Test Outcome New PCC")
		frappe.db.set_value("PCC Clearance", self.make_pcc(ccp, "Applied").name, "status", "Rejected")
		frappe.db.set_value("Candidate Country Process", ccp.name, "status", "PCC Failed")

		self.make_pcc(ccp, "Applied")

		self.assertEqual(self.ccp_status(ccp), "In Process")

	def test_a_tracker_failed_by_hand_stays_failed_when_its_pcc_changes(self):
		ccp = self.make_ccp("_Test Outcome Failed By Hand")
		pcc = self.make_pcc(ccp, "Applied")
		frappe.db.set_value("Candidate Country Process", ccp.name, "status", "PCC Failed")

		pcc.status = "Issued"
		pcc.save()

		self.assertEqual(self.ccp_status(ccp), "PCC Failed")

	def test_a_corrected_pcc_puts_a_candidate_with_a_submitted_arrival_back_to_arriving(self):
		ccp = self.make_ccp("_Test Outcome Arriving", status="Arriving")
		arrival = frappe.get_doc(
			{
				"doctype": "Arrival and Deployment",
				"candidate_name": "_Test Outcome Arriving",
				"arrival_date": "2026-10-20",
			}
		).insert()
		frappe.db.set_value(
			"Arrival and Deployment",
			arrival.name,
			{"candidate_country_process": ccp.name, "workflow_state": "Pending Onboarding"},
		)
		pcc = self.make_pcc(ccp, "Applied")
		pcc.status = "Rejected"
		pcc.save()
		self.assertEqual(self.ccp_status(ccp), "PCC Failed")

		pcc.status = "Issued"
		pcc.save()

		self.assertEqual(self.ccp_status(ccp), "Arriving")

	def test_editing_an_older_pcc_keeps_the_candidate_failed_on_the_latest_one(self):
		ccp = self.make_ccp("_Test Outcome Older PCC")
		older = self.make_pcc(ccp, "Applied")
		latest = self.make_pcc(ccp, "Applied")
		latest.status = "Rejected"
		latest.save()

		older.status = "Issued"
		older.save()

		self.assertEqual(self.ccp_status(ccp), "PCC Failed")

	def test_rejected_pcc_leaves_a_closed_tracker_alone(self):
		ccp = self.make_ccp("_Test Outcome Closed", status="Country Ban")
		pcc = self.make_pcc(ccp, "Applied")

		pcc.status = "Rejected"
		pcc.save()

		self.assertEqual(self.ccp_status(ccp), "Country Ban")
