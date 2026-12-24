# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script the Automatic Visa Cancellation Scheduler process runs on its daily timer.

The script lives on the site and moves between sites with the process export, so its body is
mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted from the
reviewed one. The body replaces the removed visa_cancellation_request.cancel_expired_visas
and its daily hook.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

from one_fm.visa_management.doctype.visa_cancellation_request.test_visa_cancellation_request import (
	DOCTYPE,
	_clear,
	_visa_request,
)
from one_fm.visa_management.doctype.visa_cancellation_request.visa_cancellation_request import (
	EXPIRY_REASON,
	live_cancellation,
)

SCRIPT_NAME = "Automatic Visa Cancellation - Raise Expiry Cancellations"

SCRIPTS = {
	SCRIPT_NAME: '''# Daily: raise a Visa Cancellation Request with the reason "Cancellation Due to Visa Expiry", PRO Operator set, for every Completed Visa Request whose visa has expired.
# PRO Operator who gets the work permit task of every request this run raises.
PRO_OPERATOR = "a.shamandi@one-fm.com"

# The map pass only queues this script on the long queue; the queued pass has in_background set and does the work.
if not task_data.get("in_background"):
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=1500,
		job_id="Automatic Visa Cancellation - Raise Expiry Cancellations",
		deduplicate=True,
		script_name="Automatic Visa Cancellation - Raise Expiry Cancellations",
	)
	result["queued"] = True
else:
	from one_fm.visa_management.doctype.visa_cancellation_request.visa_cancellation_request import (
		build_cancellation,
		live_cancellation,
	)

	EXPIRY_REASON = "Cancellation Due to Visa Expiry"

	requests = frappe.get_all(
		"Visa Request",
		filters=[
			["workflow_state", "=", "Completed"],
			["docstatus", "!=", 2],
			["visa_expiry_date", "is", "set"],
			["visa_expiry_date", "<=", frappe.utils.today()],
		],
		fields=["name", "job_applicant"],
	)

	applicants = list({row.job_applicant for row in requests if row.job_applicant})
	employed = set()
	if applicants:
		employed = set(
			frappe.get_all("Employee", filters={"job_applicant": ["in", applicants]}, pluck="job_applicant")
		)

	raised = []
	without_operator = []
	for row in requests:
		if row.job_applicant and row.job_applicant in employed:
			continue
		try:
			if live_cancellation(row.name):
				continue
			visa_request = frappe.get_doc("Visa Request", row.name)
			if not visa_request.grd_operator:
				without_operator.append(row.name)
				continue
			cancellation = build_cancellation(visa_request, EXPIRY_REASON)
			cancellation.pro_operator = PRO_OPERATOR
			cancellation.insert()
			raised.append(cancellation.name)
		except Exception:
			frappe.log_error(
				title=f"Could not raise the expiry cancellation for {row.name}",
				message=frappe.get_traceback(),
			)

	if without_operator:
		frappe.log_error(
			title="Expiry cancellations not raised: Visa Request has no GRD Operator",
			message="Set the GRD Operator on these Visa Requests. The next run raises their cancellations.\\n"
			+ "\\n".join(without_operator),
		)
	if raised or without_operator:
		frappe.db.commit()
	result["raised"] = raised
	result["without_operator"] = without_operator
''',
}


def run(in_background=True):
	"""Run the script the way the Processa engine does, with the commit suppressed.

	The script commits when it raises anything, which is right for a timer and wrong inside a
	test: the commit outlives FrappeTestCase's rollback and the seeded rows survive into other
	modules.
	"""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": frappe._dict(),
		"task_data": {"in_background": True} if in_background else {},
		"result": result,
	}
	with patch.object(frappe.db, "commit"):
		exec(SCRIPTS[SCRIPT_NAME], namespace)  # noqa: S102
	return result


def _visa_request_with_operator(suffix, **values):
	"""A Visa Request with a GRD Operator, which the script needs before it raises a cancellation."""
	visa = _visa_request(suffix, **values)
	frappe.db.set_value("Visa Request", visa, "grd_operator", "Administrator")
	return visa


def _raised_for(visa):
	return frappe.get_all(DOCTYPE, filters={"visa_request_id": visa, "docstatus": ["!=", 2]}, pluck="name")


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestRaiseExpiryCancellations(FrappeTestCase):
	def setUp(self):
		_clear()

	def tearDown(self):
		_clear()

	def test_a_completed_visa_past_its_expiry_is_raised(self):
		visa = _visa_request_with_operator("A", visa_expiry_date=add_days(today(), -1))

		run()

		self.assertEqual(len(_raised_for(visa)), 1)

	def test_one_expiring_today_is_raised(self):
		"""The story's own worked example: expiry date and current date the same day."""
		visa = _visa_request_with_operator("B", visa_expiry_date=today())

		run()

		self.assertEqual(len(_raised_for(visa)), 1)

	def test_one_expiring_later_is_not(self):
		visa = _visa_request("C", visa_expiry_date=add_days(today(), 1))

		run()

		self.assertEqual(_raised_for(visa), [])

	def test_a_request_that_never_completed_is_not(self):
		visa = _visa_request("D", workflow_state="Pending By PAM", visa_expiry_date=today())

		run()

		self.assertEqual(_raised_for(visa), [])

	def test_one_with_no_expiry_date_is_not(self):
		visa = _visa_request("E", visa_expiry_date=None)

		run()

		self.assertEqual(_raised_for(visa), [])

	def test_an_applicant_already_employed_is_skipped(self):
		employed = frappe.db.get_value("Employee", {"job_applicant": ["is", "set"]}, "job_applicant")
		if not employed:
			self.skipTest("no Employee linked to a Job Applicant on this site")
		visa = _visa_request("F", visa_expiry_date=today(), job_applicant=employed)

		run()

		self.assertEqual(_raised_for(visa), [])

	def test_running_twice_raises_only_one(self):
		visa = _visa_request_with_operator("G", visa_expiry_date=today())

		run()
		run()

		self.assertEqual(len(_raised_for(visa)), 1)

	def test_what_is_raised_has_the_expiry_reason_and_the_pro_operator(self):
		visa = _visa_request_with_operator("H", visa_expiry_date=today())

		run()

		name = live_cancellation(visa)
		self.assertIsNotNone(name)
		doc = frappe.get_doc(DOCTYPE, name)
		self.assertEqual(doc.docstatus, 0)
		self.assertEqual(doc.cancellation_reason, EXPIRY_REASON)
		self.assertEqual(doc.pro_operator, "a.shamandi@one-fm.com")

	def test_a_cancelled_visa_request_reading_completed_is_skipped_without_an_error_log(self):
		visa = _visa_request("I", visa_expiry_date=today())
		frappe.db.set_value("Visa Request", visa, "docstatus", 2)
		title = f"Could not raise the expiry cancellation for {visa}"

		run()

		self.assertEqual(_raised_for(visa), [])
		self.assertEqual(frappe.db.count("Error Log", {"method": title}), 0)
		self.assertEqual(frappe.db.count("Error Log", {"error": ["like", f"%{visa}%"]}), 0)

	def test_a_visa_request_without_a_grd_operator_is_not_raised(self):
		visa = _visa_request("K", visa_expiry_date=today())

		result = run()

		self.assertEqual(_raised_for(visa), [])
		self.assertIn(visa, result["without_operator"])
		logged = frappe.get_all(
			"Error Log",
			filters={"method": "Expiry cancellations not raised: Visa Request has no GRD Operator"},
			pluck="error",
		)
		self.assertTrue(any(visa in error for error in logged), logged)

	def test_the_map_pass_only_enqueues(self):
		visa = _visa_request("J", visa_expiry_date=today())

		with patch("frappe.enqueue") as enqueue:
			result = run(in_background=False)

		self.assertEqual(result, {"queued": True})
		self.assertEqual(enqueue.call_args.args[0], "one_fm.grd.processa.run_server_script_in_background")
		self.assertEqual(enqueue.call_args.kwargs["queue"], "long")
		self.assertEqual(enqueue.call_args.kwargs["script_name"], SCRIPT_NAME)
		self.assertEqual(_raised_for(visa), [])
