# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""PCC Clearance has no controller logic. It runs as two DocType Event site scripts,
"PCC v3 - Validate" (Before Save) and "PCC v3 - Update CCP" (After Save), so the tests that need
them skip on a site where they are missing."""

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

VALIDATE_SCRIPT = "PCC v3 - Validate"
UPDATE_CCP_SCRIPT = "PCC v3 - Update CCP"
MOVED_METHODS = (
	"validate",
	"auto_fetch_nationality",
	"update_tracker_status",
	"on_update",
	"update_ccp_outcome",
)


def setUpModule():
	global CCP_RULES
	CCP_RULES = patch_ccp_rules()
	CCP_RULES.start()


def tearDownModule():
	CCP_RULES.stop()


def require_site_scripts(*names):
	for name in names:
		if not frappe.db.exists("Server Script", {"name": name, "disabled": 0}):
			raise unittest.SkipTest(f"Server Script {name} is not on this site")


class TestPCCClearanceController(FrappeTestCase):
	def test_controller_has_no_lifecycle_hooks(self):
		from one_fm.one_fm.doctype.pcc_clearance.pcc_clearance import PCCClearance

		for method in MOVED_METHODS:
			self.assertNotIn(method, vars(PCCClearance), f"{method} moved to the site scripts")


class TestPCCClearanceSiteScripts(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		require_site_scripts(VALIDATE_SCRIPT, UPDATE_CCP_SCRIPT)

	def setUp(self):
		# DocType Event scripts only run on a bench where server scripts are enabled.
		server_scripts = patch("frappe.utils.safe_exec.is_safe_exec_enabled", return_value=True)
		server_scripts.start()
		self.addCleanup(server_scripts.stop)

	def test_saving_fills_the_nationality_and_writes_the_tracker_rows(self):
		nationality = frappe.db.get_value("Nationality", {}, "name")
		if not nationality:
			self.skipTest("No Nationality on this site")
		applicant = frappe.new_doc("Job Applicant")
		applicant.update(
			{"name": "_Test PCC Applicant", "applicant_name": "Test PCC", "one_fm_nationality": nationality}
		)
		applicant.db_insert()
		ccp = make_ccp_doc(
			[
				{"process_name": "PCC Appointment", "duration_in_days": 1, "status": "Pending"},
				{"process_name": "PCC Result", "duration_in_days": 25, "status": "Pending"},
			]
		).update(
			{
				"agency_country_process": make_agency_country_process(),
				"candidate_name": "_Test PCC Script Rows",
				"job_applicant": applicant.name,
			}
		)
		ccp.insert()

		pcc = frappe.get_doc(
			{
				"doctype": "PCC Clearance",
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


class TestPCCOutcome(FrappeTestCase):
	"""The outcome of a PCC on its tracker, which "PCC v3 - Update CCP" applies after save."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		require_site_scripts(UPDATE_CCP_SCRIPT)
		cls.agency_country_process = make_agency_country_process()

	def setUp(self):
		server_scripts = patch("frappe.utils.safe_exec.is_safe_exec_enabled", return_value=True)
		server_scripts.start()
		self.addCleanup(server_scripts.stop)

	def make_ccp(self, candidate_name, status="In Process"):
		return (
			make_ccp_doc([])
			.update(
				{
					"agency_country_process": self.agency_country_process,
					"candidate_name": candidate_name,
					"status": status,
				}
			)
			.insert()
		)

	def make_pcc(self, ccp, status):
		return frappe.get_doc(
			{"doctype": "PCC Clearance", "candidate_country_process": ccp.name, "status": status}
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
			{"doctype": "Arrival and Deployment", "candidate_name": "_Test Outcome Arriving", "arrival_date": "2026-10-20"}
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
