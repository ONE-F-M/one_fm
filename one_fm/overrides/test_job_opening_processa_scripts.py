# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-003529: the Job Opening Lifecycle process map's Server Scripts.

The six Processa Server Script bodies live on the sites, not in this repo, so the logic that
matters is mirrored here as plain functions (same inputs, same process variables out) and
asserted against what the brief says each script must do. The doc is a plain object and the
ERF lookup is injected, so the tests need no Job Opening, ERF or HRMS fixtures. Core's
"Closed On" stamp is simulated by FakeJobOpening.save(); that part is not run against HRMS.

Only Validate, Check dates and Record Closed On carry logic; Show Validation Message and
Publish Job Opening just message / set the flag and are not mirrored.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, today

MSG_VALID_TILL_BEFORE_CREATED = "Job Post Valid Till cannot be before the Job Opening Created date."
MSG_VALID_TILL_PAST = "Job Post Valid Till cannot be before today."
MSG_ERF_NOT_ACCEPTED = "The ERF must be Accepted before the Job Opening can be published."


class FakeJobOpening(frappe._dict):
	"""A Job Opening stand-in that counts saves and stamps Closed On the way core does."""

	def __init__(self, **kwargs):
		values = {
			"status": "Open",
			"publish": 0,
			"allow_easy_apply": 0,
			"one_fm_erf": "ERF-TEST-0001",
			"one_fm_job_opening_created": today(),
			"one_fm_job_post_valid_till": None,
			"closed_on": None,
			"job_requisition": None,
		}
		values.update(kwargs)
		super().__init__(values)
		self.save_count = 0

	def save(self):
		self.save_count += 1
		if self.status == "Closed" and not self.closed_on:
			self.closed_on = today()


def validate_job_opening(doc, get_erf_status):
	"""Mirror of the "Validate Job Opening" script. Returns the process variables; never throws."""
	try:
		valid_till = getdate(doc.one_fm_job_post_valid_till) if doc.one_fm_job_post_valid_till else None
		created = getdate(doc.one_fm_job_opening_created) if doc.one_fm_job_opening_created else None

		dates_valid = not (valid_till and created and valid_till < created)
		valid_till_valid = not (valid_till and valid_till < getdate(today()))
		erf_accepted = bool(doc.one_fm_erf) and get_erf_status(doc.one_fm_erf) == "Accepted"

		message = ""
		if not dates_valid:
			message = MSG_VALID_TILL_BEFORE_CREATED
		elif not valid_till_valid:
			message = MSG_VALID_TILL_PAST
		elif not erf_accepted:
			message = MSG_ERF_NOT_ACCEPTED

		return {
			"valid": not message,
			"message": message,
			"dates_valid": dates_valid,
			"valid_till_valid": valid_till_valid,
			"erf_accepted": erf_accepted,
			# core's save already refuses a Job Opening over its Staffing Plan vacancies;
			# the key stays because the gateways of the old running instances read it
			"vacancy_available": True,
		}
	except Exception as e:
		return {
			"valid": False,
			"message": f"Job Opening could not be validated: {e}",
			"dates_valid": False,
			"valid_till_valid": False,
			"erf_accepted": False,
			"vacancy_available": False,
		}


def check_job_opening_dates(doc):
	"""Mirror of the "Check Job Opening dates" script: close, unpublish or none."""
	if doc.status == "Closed":
		return "close"
	if doc.publish and doc.one_fm_job_post_valid_till:
		if getdate(doc.one_fm_job_post_valid_till) < getdate(today()):
			return "unpublish"
	return "none"


def record_closed_on_date(doc):
	"""Mirror of the "Record Closed On date" script: close, unpublish and let core stamp Closed On."""
	if doc.status != "Closed" or doc.publish or doc.allow_easy_apply:
		doc.status = "Closed"
		doc.publish = 0
		doc.allow_easy_apply = 0
		doc.save()
	return {"has_job_requisition": False}


def erf_status(status):
	return lambda erf: status


class TestValidateJobOpening(FrappeTestCase):
	def test_valid_till_before_created_date_is_refused(self):
		doc = FakeJobOpening(
			one_fm_job_opening_created=today(),
			one_fm_job_post_valid_till=add_days(today(), -1),
		)
		result = validate_job_opening(doc, erf_status("Accepted"))

		self.assertIs(result["valid"], False)
		self.assertEqual(result["message"], MSG_VALID_TILL_BEFORE_CREATED)
		self.assertIs(result["dates_valid"], False)

	def test_valid_till_before_today_is_refused(self):
		# created in the past, so the dates are in order but the opening has already expired
		doc = FakeJobOpening(
			one_fm_job_opening_created=add_days(today(), -10),
			one_fm_job_post_valid_till=add_days(today(), -1),
		)
		result = validate_job_opening(doc, erf_status("Accepted"))

		self.assertIs(result["valid"], False)
		self.assertEqual(result["message"], MSG_VALID_TILL_PAST)
		self.assertIs(result["dates_valid"], True)
		self.assertIs(result["valid_till_valid"], False)

	def test_erf_that_is_not_accepted_is_refused(self):
		doc = FakeJobOpening(one_fm_job_post_valid_till=add_days(today(), 5))
		result = validate_job_opening(doc, erf_status("Closed"))

		self.assertIs(result["valid"], False)
		self.assertEqual(result["message"], MSG_ERF_NOT_ACCEPTED)
		self.assertIs(result["erf_accepted"], False)

	def test_valid_when_everything_is_in_order(self):
		doc = FakeJobOpening(one_fm_job_post_valid_till=add_days(today(), 5))
		result = validate_job_opening(doc, erf_status("Accepted"))

		self.assertIs(result["valid"], True)
		self.assertEqual(result["message"], "")

	def test_valid_without_a_valid_till(self):
		# 44 of 483 production openings have a Valid Till; the rest must still pass
		doc = FakeJobOpening(one_fm_job_post_valid_till=None)
		self.assertIs(validate_job_opening(doc, erf_status("Accepted"))["valid"], True)

	def test_valid_till_today_is_still_valid(self):
		doc = FakeJobOpening(one_fm_job_post_valid_till=today())
		self.assertIs(validate_job_opening(doc, erf_status("Accepted"))["valid"], True)

	def test_it_sets_the_keys_the_old_instances_read(self):
		doc = FakeJobOpening(one_fm_job_post_valid_till=add_days(today(), 5))
		result = validate_job_opening(doc, erf_status("Accepted"))

		for key in ("dates_valid", "valid_till_valid", "erf_accepted", "vacancy_available"):
			with self.subTest(key=key):
				self.assertIn(key, result)
				self.assertIs(result[key], True)

	def test_it_never_throws(self):
		def broken_lookup(erf):
			raise frappe.DoesNotExistError("ERF gone")

		result = validate_job_opening(FakeJobOpening(), broken_lookup)
		self.assertIs(result["valid"], False)

		# a malformed date must not throw either
		result = validate_job_opening(
			FakeJobOpening(one_fm_job_post_valid_till="not-a-date"), erf_status("Accepted")
		)
		self.assertIs(result["valid"], False)

	def test_an_opening_with_no_erf_is_not_valid(self):
		result = validate_job_opening(FakeJobOpening(one_fm_erf=None), erf_status("Accepted"))
		self.assertIs(result["valid"], False)
		self.assertIs(result["erf_accepted"], False)


class TestCheckJobOpeningDates(FrappeTestCase):
	def test_closed_opening_returns_close(self):
		self.assertEqual(check_job_opening_dates(FakeJobOpening(status="Closed")), "close")

	def test_closed_wins_over_an_expired_valid_till(self):
		doc = FakeJobOpening(
			status="Closed", publish=1, one_fm_job_post_valid_till=add_days(today(), -3)
		)
		self.assertEqual(check_job_opening_dates(doc), "close")

	def test_published_opening_past_valid_till_returns_unpublish(self):
		doc = FakeJobOpening(publish=1, one_fm_job_post_valid_till=add_days(today(), -1))
		self.assertEqual(check_job_opening_dates(doc), "unpublish")

	def test_published_opening_still_in_date_returns_none(self):
		doc = FakeJobOpening(publish=1, one_fm_job_post_valid_till=add_days(today(), 1))
		self.assertEqual(check_job_opening_dates(doc), "none")

	def test_published_opening_valid_till_today_returns_none(self):
		doc = FakeJobOpening(publish=1, one_fm_job_post_valid_till=today())
		self.assertEqual(check_job_opening_dates(doc), "none")

	def test_unpublished_opening_past_valid_till_returns_none(self):
		doc = FakeJobOpening(publish=0, one_fm_job_post_valid_till=add_days(today(), -1))
		self.assertEqual(check_job_opening_dates(doc), "none")

	def test_open_opening_without_valid_till_returns_none(self):
		self.assertEqual(check_job_opening_dates(FakeJobOpening(publish=1)), "none")


class TestRecordClosedOnDate(FrappeTestCase):
	def test_close_unpublishes_and_core_stamps_closed_on(self):
		doc = FakeJobOpening(status="Open", publish=1, allow_easy_apply=1)

		record_closed_on_date(doc)

		self.assertEqual(doc.status, "Closed")
		self.assertEqual(doc.publish, 0)
		self.assertEqual(doc.allow_easy_apply, 0)
		self.assertEqual(doc.closed_on, today())
		self.assertEqual(doc.save_count, 1)

	def test_it_reports_no_job_requisition(self):
		# core's on_update owns the Job Requisition; the key only feeds the old gateways
		result = record_closed_on_date(FakeJobOpening(status="Open"))
		self.assertIs(result["has_job_requisition"], False)

	def test_second_run_makes_no_new_save(self):
		doc = FakeJobOpening(status="Open", publish=1, allow_easy_apply=1)

		record_closed_on_date(doc)
		closed_on = doc.closed_on
		record_closed_on_date(doc)

		self.assertEqual(doc.save_count, 1)
		self.assertEqual(doc.closed_on, closed_on)

	def test_an_opening_closed_elsewhere_is_not_saved_again(self):
		doc = FakeJobOpening(status="Closed", closed_on=add_days(today(), -2))

		record_closed_on_date(doc)

		self.assertEqual(doc.save_count, 0)
		self.assertEqual(doc.closed_on, add_days(today(), -2))

	def test_a_closed_opening_that_is_still_published_is_unpublished(self):
		# closed by the ERF, HRMS or the form: the next daily check lands here
		doc = FakeJobOpening(status="Closed", publish=1, allow_easy_apply=1, closed_on=today())

		record_closed_on_date(doc)

		self.assertEqual((doc.publish, doc.allow_easy_apply, doc.save_count), (0, 0, 1))


class TestDeleteJobOpeningClientScriptPatch(FrappeTestCase):
	def test_deletes_the_client_script_when_it_exists(self):
		from one_fm.patches.v15_0 import delete_job_opening_client_script as patch_module

		with patch.object(patch_module.frappe.db, "exists", return_value=True) as exists, patch.object(
			patch_module.frappe, "delete_doc"
		) as delete_doc:
			patch_module.execute()

		exists.assert_called_once_with("Client Script", "Job Opening-Client")
		self.assertEqual(delete_doc.call_count, 1)
		self.assertEqual(delete_doc.call_args.args, ("Client Script", "Job Opening-Client"))

	def test_does_nothing_when_it_is_already_gone(self):
		from one_fm.patches.v15_0 import delete_job_opening_client_script as patch_module

		with patch.object(patch_module.frappe.db, "exists", return_value=None), patch.object(
			patch_module.frappe, "delete_doc"
		) as delete_doc:
			patch_module.execute()

		delete_doc.assert_not_called()
