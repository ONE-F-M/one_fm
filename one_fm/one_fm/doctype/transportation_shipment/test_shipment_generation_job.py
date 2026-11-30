# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt
"""The canvas Generate Shipments button runs generation as a background job."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.transportation_shipment import shipment_generator as gen

GEN = "one_fm.one_fm.doctype.transportation_shipment.shipment_generator"
IS_ENQUEUED = "frappe.utils.background_jobs.is_job_enqueued"


class TestShipmentGenerationJob(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.cache.delete_value(gen.GENERATION_RUN_KEY)
		frappe.cache.delete_value(gen.GENERATION_RESULT_KEY)

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_enqueue_queues_one_long_job(self):
		with patch(IS_ENQUEUED, return_value=False), patch("frappe.enqueue") as enqueue:
			res = gen.enqueue_transportation_shipments()
		self.assertEqual(res["status"], "queued")
		self.assertEqual(frappe.cache.get_value(gen.GENERATION_RUN_KEY), res["run_id"])
		kwargs = enqueue.call_args.kwargs
		self.assertEqual(enqueue.call_args.args[0], f"{GEN}.run_generation_job")
		self.assertEqual(kwargs["queue"], "long")
		self.assertEqual(kwargs["job_id"], gen.GENERATION_JOB_ID)
		self.assertTrue(kwargs["deduplicate"])
		self.assertEqual(kwargs["run_id"], res["run_id"])

	def test_enqueue_joins_the_running_job(self):
		frappe.cache.set_value(gen.GENERATION_RUN_KEY, "run-a")
		with patch(IS_ENQUEUED, return_value=True), patch("frappe.enqueue") as enqueue:
			res = gen.enqueue_transportation_shipments()
		self.assertEqual(res, {"run_id": "run-a", "status": "running"})
		enqueue.assert_not_called()

	def test_enqueue_needs_a_generate_role(self):
		user = "test_shipgen_norole@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc({"doctype": "User", "email": user, "first_name": "NoRole", "send_welcome_email": 0}).insert(
				ignore_permissions=True
			)
		frappe.set_user(user)
		# only_for returns early in test mode.
		with patch.dict(frappe.flags, {"in_test": False}), patch("frappe.enqueue") as enqueue:
			self.assertRaises(frappe.PermissionError, gen.enqueue_transportation_shipments)
			self.assertRaises(frappe.PermissionError, gen.get_generation_status, "run-a")
		enqueue.assert_not_called()

	def test_job_stores_the_summary(self):
		with patch(f"{GEN}.generate_transportation_shipments", return_value={"created": 2}):
			gen.run_generation_job("run-b")
		self.assertEqual(
			gen.get_generation_status("run-b"), {"run_id": "run-b", "status": "done", "summary": {"created": 2}}
		)

	def test_job_stores_the_failure(self):
		with patch(f"{GEN}.generate_transportation_shipments", side_effect=frappe.ValidationError("boom")):
			gen.run_generation_job("run-c")
		res = gen.get_generation_status("run-c")
		self.assertEqual((res["status"], res["error"]), ("failed", "boom"))

	def test_status_running_then_lost(self):
		frappe.cache.set_value(gen.GENERATION_RUN_KEY, "run-d")
		with patch(IS_ENQUEUED, return_value=True):
			self.assertEqual(gen.get_generation_status("run-d")["status"], "running")
		# The job is gone and never wrote a result: the worker died or timed out.
		with patch(IS_ENQUEUED, return_value=False):
			self.assertEqual(gen.get_generation_status("run-d")["status"], "lost")

	def test_status_ignores_another_runs_result(self):
		frappe.cache.set_value(gen.GENERATION_RESULT_KEY, {"run_id": "old", "status": "done", "summary": {}})
		with patch(IS_ENQUEUED, return_value=False):
			self.assertEqual(gen.get_generation_status("run-e")["status"], "lost")
