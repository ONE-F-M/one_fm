# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts behind Candidate Country Process.

"CCP - Rules" holds the rules the controller loads through processa_rules.site_rules.
"CCP v4 - Apply Recruiter Action" is a script task in the Candidate Country Process Lifecycle map.
Both live on the site, so their bodies are mirrored here. test_site_scripts_match_this_file catches
a site copy that has drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.candidate_country_process.candidate_country_process import apply_ccp_outcome

RULES = "CCP - Rules"
RECRUITER_ACTION = "CCP v4 - Apply Recruiter Action"
# What the Script Approval Request for "CCP - Rules" approves on the site.
RULES_APPROVED = frozenset({"one_fm.visa_management.doctype.visa_request.visa_request.cancelled_visa_requests"})

SCRIPTS = {
	RULES: '''# Candidate Country Process rules the process owner may change. Not a map step: the controller and the
# Python callers run these functions through one_fm.one_fm.processa_rules.site_rules.
# Ported from candidate_country_process.py: the Job Offer Issuance block of validate and get_ccp_outcome.
from one_fm.visa_management.doctype.visa_request.visa_request import cancelled_visa_requests


def complete_job_offer_row(doc):
	"""With a Job Offer linked, a Pending "Job Offer Issuance" row becomes Offer Accepted."""
	if not doc.job_offer:
		return
	for row in doc.agency_process_details:
		if row.process_name == "Job Offer Issuance" and row.status == "Pending":
			row.status = "Offer Accepted"
			row.reference_name = doc.job_offer
			if not row.actual_date:
				row.actual_date = doc.start_date


def ccp_outcome(ccp_name):
	"""Visa Cancelled when a cancellation of its visa is Completed, PCC Failed when its latest PCC is Rejected."""
	linked_by = {"candidate_country_process": ccp_name}
	job_offer = frappe.db.get_value("Candidate Country Process", ccp_name, "job_offer")
	if job_offer:
		linked_by["job_offer"] = job_offer
	visa_requests = frappe.get_all("Visa Request", or_filters=linked_by, pluck="name")
	if visa_requests and cancelled_visa_requests(visa_requests):
		return "Visa Cancelled"

	latest_pcc = frappe.get_all(
		"PCC Clearance",
		filters={"candidate_country_process": ccp_name},
		pluck="status",
		order_by="creation desc",
		limit=1,
	)
	if latest_pcc == ["Rejected"]:
		return "PCC Failed"
	return None
''',
	RECRUITER_ACTION: '''# Runs after Put On Hold, Resume, Tasreeh Cancelled, Candidate Dropped Offer or Country Ban.
# Re-reads the live status: sub-processes set it with db.set_value, so the map's copy can be out of date.
# A final status already set is kept, with a message.
# Put On Hold remembers the status it replaces; Resume puts it back (In Process when none was remembered).
FINAL_STATUSES = (
	"Joined", "Medically unfit", "Tasreeh Cancelled", "PCC Failed", "Visa Issuance Blocker",
	"Candidate Dropped Offer", "Country Ban", "Visa Cancelled",
)
ACTION_STATUS = {
	"Put On Hold": "on Hold",
	"Tasreeh Cancelled": "Tasreeh Cancelled",
	"Candidate Dropped Offer": "Candidate Dropped Offer",
	"Country Ban": "Country Ban",
}

action = task_data.get("action") or ""
current = frappe.db.get_value("Candidate Country Process", doc.name, "status") or ""
result["final_status_kept"] = current in FINAL_STATUSES

if result["final_status_kept"]:
	frappe.msgprint(
		_("This tracker is already {0}, so {1} did not change it. Use Close Process to close it.").format(current, action),
		title=_("Status kept"),
		indicator="orange",
	)
	new_status = current
elif action == "Resume":
	remembered = task_data.get("status_before_hold")
	if current != "on Hold":
		# A sub-process moved the tracker while it was on hold: keep its status.
		new_status = current
	elif remembered and remembered != "on Hold":
		new_status = remembered
	else:
		new_status = "In Process"
else:
	new_status = ACTION_STATUS.get(action, current)
	if action == "Put On Hold" and current != "on Hold":
		result["status_before_hold"] = current

if new_status != current:
	frappe.db.set_value("Candidate Country Process", doc.name, "status", new_status)
result["ccp_status"] = new_status
result["action"] = ""
''',
}


def rules_namespace():
	"""The functions "CCP - Rules" defines, loaded the way site_rules loads them."""
	namespace = {"__builtins__": __builtins__, "frappe": frappe, "doc": frappe._dict(), "task_data": {},
		"result": {}, "context_doctype": "", "context_docname": "", "bpmn_id": ""}
	exec(SCRIPTS[RULES], namespace)
	return namespace


def patch_ccp_rules():
	"""A patcher that serves the mirrored "CCP - Rules" to the controller, for tests that are not about the script."""
	return patch(
		"one_fm.one_fm.doctype.candidate_country_process.candidate_country_process.ccp_rules",
		side_effect=rules_namespace,
	)


def insert_rules_script():
	"""Put the mirrored "CCP - Rules" on the site, approved, for the length of the test."""
	if frappe.db.exists("Server Script", RULES):
		frappe.db.set_value("Server Script", RULES, "script", SCRIPTS[RULES])
	else:
		frappe.get_doc(
			{
				"doctype": "Server Script",
				"name": RULES,
				"script_type": "API",
				"api_method": "ccp___rules",
				"script": SCRIPTS[RULES],
			}
		).insert(ignore_permissions=True)
	return patch("one_fm.one_fm.processa_rules.approved_items", return_value=RULES_APPROVED)


def run(script_name, doc, **task_data):
	"""Run a map script the way the Processa engine does and return its result."""
	result = {}
	namespace = dict(task_data)
	namespace.update(
		{
			"frappe": frappe,
			"_": frappe._,
			"doc": doc,
			"task_data": task_data,
			"result": result,
			"context_doctype": "Candidate Country Process",
			"context_docname": doc.name,
			"bpmn_id": "test",
		}
	)
	with patch("frappe.msgprint"):
		exec(SCRIPTS[script_name], namespace)
	return result


def make_tracker(status="In Process", **values):
	# Imported here: that module imports this one.
	from one_fm.one_fm.doctype.candidate_country_process.test_candidate_country_process import (
		make_agency_country_process,
	)

	doc = frappe.get_doc(
		{
			"doctype": "Candidate Country Process",
			"candidate_name": f"_Test CCP {frappe.generate_hash(length=8)}",
			"agency_country_process": make_agency_country_process(),
			"start_date": "2026-08-23",
			"status": status,
			"agency_process_details": [
				{"process_name": "Job Offer Issuance", "duration_in_days": 1, "status": "Pending"},
				{"process_name": "Medical Result", "duration_in_days": 30, "status": "Pending"},
			],
		}
	)
	doc.update(values)
	return doc.insert()


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), f"Server Script {name} differs from the reviewed copy")


class TestCCPRules(FrappeTestCase):
	def setUp(self):
		approval = insert_rules_script()
		approval.start()
		self.addCleanup(approval.stop)

	def test_linked_job_offer_completes_only_the_pending_job_offer_row(self):
		doc = frappe.get_doc(
			{
				"doctype": "Candidate Country Process",
				"start_date": "2026-08-23",
				"job_offer": "_Test CCP JO",
				"agency_process_details": [
					{"process_name": "Job Offer Issuance", "status": "Pending"},
					{"process_name": "Medical Result", "status": "Pending"},
				],
			}
		)

		doc.run_method("validate")

		job_offer_row, medical_row = doc.agency_process_details
		self.assertEqual(job_offer_row.status, "Offer Accepted")
		self.assertEqual(job_offer_row.reference_name, "_Test CCP JO")
		self.assertEqual(str(job_offer_row.actual_date), "2026-08-23")
		self.assertEqual(medical_row.status, "Pending")
		self.assertFalse(medical_row.actual_date)

	def test_without_a_job_offer_the_rows_are_left(self):
		doc = frappe.get_doc(
			{
				"doctype": "Candidate Country Process",
				"start_date": "2026-08-23",
				"agency_process_details": [{"process_name": "Job Offer Issuance", "status": "Pending"}],
			}
		)
		rules_namespace()["complete_job_offer_row"](doc)
		self.assertEqual(doc.agency_process_details[0].status, "Pending")

	def test_completed_visa_cancellation_gives_visa_cancelled(self):
		ccp = make_tracker()
		with patch(
			"one_fm.visa_management.doctype.visa_request.visa_request.cancelled_visa_requests",
			return_value=["_Test CCP VR"],
		):
			visa_request = frappe.new_doc("Visa Request")
			visa_request.update({"name": "_Test CCP VR", "candidate_country_process": ccp.name})
			visa_request.db_insert()
			self.assertEqual(apply_ccp_outcome(ccp.name), "Visa Cancelled")
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "Visa Cancelled")

	def test_latest_rejected_pcc_gives_pcc_failed(self):
		ccp = make_tracker()
		frappe.get_doc(
			{"doctype": "PCC Clearance", "candidate_country_process": ccp.name, "status": "Rejected"}
		).insert()
		self.assertEqual(apply_ccp_outcome(ccp.name), "PCC Failed")
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "PCC Failed")

	def test_no_outcome_leaves_the_tracker(self):
		ccp = make_tracker()
		self.assertIsNone(apply_ccp_outcome(ccp.name))
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "In Process")

	def test_a_closed_tracker_keeps_its_status(self):
		ccp = make_tracker(status="Joined")
		frappe.get_doc(
			{"doctype": "PCC Clearance", "candidate_country_process": ccp.name, "status": "Rejected"}
		).insert()
		self.assertEqual(apply_ccp_outcome(ccp.name), "PCC Failed")
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "Joined")

	def test_a_save_without_the_script_throws(self):
		frappe.db.delete("Server Script", {"name": RULES})
		with self.assertRaises(frappe.ValidationError) as raised:
			make_tracker()
		self.assertIn("Server Script CCP - Rules is missing", str(raised.exception))


class TestApplyRecruiterAction(FrappeTestCase):
	def setUp(self):
		approval = insert_rules_script()
		approval.start()
		self.addCleanup(approval.stop)

	def status(self, ccp):
		return frappe.db.get_value("Candidate Country Process", ccp.name, "status")

	def test_put_on_hold_remembers_the_status_and_resume_puts_it_back(self):
		ccp = make_tracker(status="Arriving")
		held = run(RECRUITER_ACTION, ccp, action="Put On Hold")
		self.assertEqual(self.status(ccp), "on Hold")
		self.assertEqual(held["status_before_hold"], "Arriving")
		self.assertEqual(held["action"], "")

		resumed = run(RECRUITER_ACTION, ccp, action="Resume", status_before_hold=held["status_before_hold"])
		self.assertEqual(self.status(ccp), "Arriving")
		self.assertEqual(resumed["ccp_status"], "Arriving")

	def test_resume_without_a_remembered_status_gives_in_process(self):
		ccp = make_tracker(status="on Hold")
		run(RECRUITER_ACTION, ccp, action="Resume")
		self.assertEqual(self.status(ccp), "In Process")

	def test_resume_keeps_a_status_a_sub_process_set_while_on_hold(self):
		ccp = make_tracker(status="on Hold")
		frappe.db.set_value("Candidate Country Process", ccp.name, "status", "Arriving")
		run(RECRUITER_ACTION, ccp, action="Resume", status_before_hold="In Process")
		self.assertEqual(self.status(ccp), "Arriving")

	def test_closing_action_sets_its_status(self):
		for action in ("Tasreeh Cancelled", "Candidate Dropped Offer", "Country Ban"):
			ccp = make_tracker()
			result = run(RECRUITER_ACTION, ccp, action=action)
			self.assertEqual(self.status(ccp), action)
			self.assertFalse(result["final_status_kept"])

	def test_a_final_status_is_kept(self):
		ccp = make_tracker(status="Joined")
		result = run(RECRUITER_ACTION, ccp, action="Put On Hold")
		self.assertTrue(result["final_status_kept"])
		self.assertEqual(result["ccp_status"], "Joined")
		self.assertEqual(self.status(ccp), "Joined")
		self.assertNotIn("status_before_hold", result)
