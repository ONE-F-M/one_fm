# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Job Opening Lifecycle map runs.

The scripts live on the site and move between sites with the process export, so their bodies are
mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted from the
reviewed one. The other tests run the mirrored bodies the way Processa does.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

VALIDATE = "Validate Job Opening"
SHOW_MESSAGE = "Show Validation Message"
PUBLISH = "Publish Job Opening"
CHECK_DATES = "Check Job Opening dates"
UNPUBLISH = "Unpublished by daily job (Status stays Open)"
RECORD_CLOSED = "Record Closed On date"

SCRIPTS = {
	VALIDATE: '''# Runs when the recruiter picks Publish. Sets result["valid"] and the list of problems; never throws.
# Closes On vs Posted On and the Staffing Plan vacancy check stay in HRMS JobOpening.validate (the save already refuses them).
today = frappe.utils.getdate(frappe.utils.today())
errors = []

# Job Post Valid Till rules (moved from public/js/doctype_js/job_opening.js validate_date)
valid_till_valid = True
valid_till = doc.get("one_fm_job_post_valid_till")
if valid_till:
    valid_till = frappe.utils.getdate(valid_till)
    created = doc.get("one_fm_job_opening_created")
    if created and valid_till < frappe.utils.getdate(created):
        valid_till_valid = False
        errors.append(frappe._("Job Post Valid Till Date cannot be before Job Opening Created Date"))
    if valid_till < today:
        valid_till_valid = False
        errors.append(frappe._("Job Post Valid Till Date cannot be before Today"))

# The ERF must still be Accepted
erf_accepted = True
if doc.get("one_fm_erf"):
    erf_status = frappe.db.get_value("ERF", doc.one_fm_erf, "status")
    if erf_status != "Accepted":
        erf_accepted = False
        errors.append(frappe._("ERF {0} is {1}; it must be Accepted.").format(doc.one_fm_erf, erf_status or frappe._("missing")))

result["valid"] = not errors
result["validation_errors"] = errors
result["valid_till_valid"] = valid_till_valid
result["erf_accepted"] = erf_accepted
# Read by the gateways of instances started on the 2026-10-18 model; core validate already enforces both.
result["dates_valid"] = True
result["vacancy_available"] = True
''',
	SHOW_MESSAGE: '''# Tells the recruiter what to fix before the Job Opening goes back to them for review.
errors = task_data.get("validation_errors") or []

if errors:
    message = frappe._("Job Opening needs fixing before it can be published:") + "<br>" + "<br>".join(
        "• " + frappe.utils.escape_html(str(e)) for e in errors
    )
    doc.add_comment("Comment", message)
    frappe.msgprint(message, title=frappe._("Job Opening validation"), indicator="red")
    result["validation_message"] = message
''',
	PUBLISH: '''# Publishes the Job Opening on the website (portal lists status Open and publish 1).
if not doc.publish or doc.status != "Open":
    doc.publish = 1
    doc.status = "Open"
    doc.save()
result["published"] = True
''',
	CHECK_DATES: '''# Daily check (read-only). "close" once the opening is Closed: by the recruiter on the form, by the HRMS
# daily close_expired_job_openings (Closes On passed) or by ERF close_job_opening (ERF Closed/Cancelled).
# The map does not repeat those rules. "unpublish" once Job Post Valid Till has passed.
today = frappe.utils.getdate(frappe.utils.today())
valid_till = doc.get("one_fm_job_post_valid_till")
next_step = "none"

if doc.status == "Closed":
    next_step = "close"
elif doc.publish and valid_till and frappe.utils.getdate(valid_till) < today:
    next_step = "unpublish"

result["next_step"] = next_step
''',
	UNPUBLISH: '''# Takes the job post off the website once Job Post Valid Till has passed; status stays Open.
today = frappe.utils.getdate(frappe.utils.today())
valid_till = doc.get("one_fm_job_post_valid_till")
expired = bool(doc.publish and valid_till and frappe.utils.getdate(valid_till) < today)

if expired:
    frappe.db.set_value("Job Opening", doc.name, {"publish": 0, "allow_easy_apply": 0})

result["unpublished"] = expired
''',
	RECORD_CLOSED: '''# Closes the Job Opening and takes it off the website. The save runs HRMS JobOpening:
# update_closing_date clears Closes On and stamps Closed On, on_update marks a linked Job Requisition Filled.
if doc.status != "Closed" or doc.publish or doc.allow_easy_apply:
    doc.status = "Closed"
    doc.publish = 0
    doc.allow_easy_apply = 0
    doc.save()

result["closed"] = True
# Keeps instances started on the 2026-10-18 model off the retired Mark Job Requisition as Filled step.
result["has_job_requisition"] = False
''',
}


class FakeJobOpening(frappe._dict):
	"""Counts saves and stamps Closed On on close, as HRMS JobOpening.update_closing_date does."""

	def save(self):
		self.save_count = (self.save_count or 0) + 1
		if self.status == "Closed" and not self.closed_on:
			self.closed_on = today()

	def add_comment(self, *args):
		self.comments = (self.comments or 0) + 1


def make_doc(**fields):
	doc = FakeJobOpening(
		name="HR-OPN-2026-0001",
		status="Open",
		publish=0,
		allow_easy_apply=0,
		one_fm_erf="ERF-0001",
		one_fm_job_opening_created=today(),
		one_fm_job_post_valid_till=None,
		closed_on=None,
	)
	doc.update(fields)
	return doc


def run(name, doc, task_data=None):
	result = {}
	exec(SCRIPTS[name], {"frappe": frappe, "doc": doc, "task_data": task_data or {}, "result": result})
	return result


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestValidateJobOpening(FrappeTestCase):
	def validate(self, erf_status="Accepted", **fields):
		with patch.object(frappe.db, "get_value", return_value=erf_status):
			return run(VALIDATE, make_doc(**fields))

	def test_valid_when_everything_is_in_order(self):
		result = self.validate(one_fm_job_post_valid_till=add_days(today(), 5))
		self.assertIs(result["valid"], True)
		self.assertEqual(result["validation_errors"], [])

	def test_valid_without_a_valid_till(self):
		self.assertIs(self.validate()["valid"], True)

	def test_valid_till_today_is_valid(self):
		self.assertIs(self.validate(one_fm_job_post_valid_till=today())["valid"], True)

	def test_valid_till_before_created_date_is_refused(self):
		result = self.validate(
			one_fm_job_opening_created=add_days(today(), 10), one_fm_job_post_valid_till=add_days(today(), 5)
		)
		self.assertIs(result["valid"], False)
		self.assertIs(result["valid_till_valid"], False)
		self.assertEqual(result["validation_errors"], ["Job Post Valid Till Date cannot be before Job Opening Created Date"])

	def test_valid_till_before_today_is_refused(self):
		result = self.validate(
			one_fm_job_opening_created=add_days(today(), -10), one_fm_job_post_valid_till=add_days(today(), -1)
		)
		self.assertIs(result["valid"], False)
		self.assertEqual(result["validation_errors"], ["Job Post Valid Till Date cannot be before Today"])

	def test_erf_that_is_not_accepted_is_refused(self):
		result = self.validate(erf_status="Closed")
		self.assertIs(result["valid"], False)
		self.assertIs(result["erf_accepted"], False)
		self.assertIn("ERF-0001", result["validation_errors"][0])

	def test_missing_erf_record_is_refused_without_throwing(self):
		result = self.validate(erf_status=None)
		self.assertIs(result["valid"], False)

	def test_it_sets_the_keys_the_old_instances_read(self):
		result = self.validate()
		for key in ("dates_valid", "valid_till_valid", "erf_accepted", "vacancy_available"):
			self.assertIs(result[key], True, key)


class TestShowValidationMessage(FrappeTestCase):
	def test_errors_are_commented_and_shown(self):
		doc = make_doc()
		with patch.object(frappe, "msgprint") as msgprint:
			result = run(SHOW_MESSAGE, doc, {"validation_errors": ["<b>Bad</b>"]})
		self.assertEqual(doc.comments, 1)
		msgprint.assert_called_once()
		self.assertIn("&lt;b&gt;Bad&lt;/b&gt;", result["validation_message"])

	def test_no_errors_does_nothing(self):
		doc = make_doc()
		with patch.object(frappe, "msgprint") as msgprint:
			run(SHOW_MESSAGE, doc)
		msgprint.assert_not_called()
		self.assertIsNone(doc.comments)


class TestPublishJobOpening(FrappeTestCase):
	def test_publishes_once(self):
		doc = make_doc()
		self.assertIs(run(PUBLISH, doc)["published"], True)
		run(PUBLISH, doc)
		self.assertEqual((doc.publish, doc.status, doc.save_count), (1, "Open", 1))


class TestCheckJobOpeningDates(FrappeTestCase):
	def check(self, **fields):
		return run(CHECK_DATES, make_doc(**fields))["next_step"]

	def test_closed_opening_closes(self):
		self.assertEqual(self.check(status="Closed"), "close")
		self.assertEqual(self.check(status="Closed", publish=1, one_fm_job_post_valid_till=add_days(today(), -3)), "close")

	def test_published_opening_past_valid_till_unpublishes(self):
		self.assertEqual(self.check(publish=1, one_fm_job_post_valid_till=add_days(today(), -1)), "unpublish")

	def test_otherwise_none(self):
		self.assertEqual(self.check(publish=1, one_fm_job_post_valid_till=today()), "none")
		self.assertEqual(self.check(publish=0, one_fm_job_post_valid_till=add_days(today(), -1)), "none")
		self.assertEqual(self.check(publish=1), "none")


class TestUnpublishedByDailyJob(FrappeTestCase):
	def test_expired_post_is_unpublished(self):
		with patch.object(frappe.db, "set_value") as set_value:
			result = run(UNPUBLISH, make_doc(publish=1, one_fm_job_post_valid_till=add_days(today(), -1)))
		set_value.assert_called_once_with("Job Opening", "HR-OPN-2026-0001", {"publish": 0, "allow_easy_apply": 0})
		self.assertIs(result["unpublished"], True)

	def test_post_in_date_is_left_alone(self):
		with patch.object(frappe.db, "set_value") as set_value:
			result = run(UNPUBLISH, make_doc(publish=1, one_fm_job_post_valid_till=today()))
		set_value.assert_not_called()
		self.assertIs(result["unpublished"], False)


class TestRecordClosedOnDate(FrappeTestCase):
	def test_close_unpublishes_and_stamps_closed_on(self):
		doc = make_doc(publish=1, allow_easy_apply=1)
		result = run(RECORD_CLOSED, doc)
		self.assertEqual((doc.status, doc.publish, doc.allow_easy_apply, doc.closed_on), ("Closed", 0, 0, today()))
		self.assertIs(result["has_job_requisition"], False)

	def test_second_run_makes_no_new_save(self):
		doc = make_doc(publish=1)
		run(RECORD_CLOSED, doc)
		run(RECORD_CLOSED, doc)
		self.assertEqual(doc.save_count, 1)

	def test_opening_closed_elsewhere_and_unpublished_is_not_saved(self):
		doc = make_doc(status="Closed", closed_on=add_days(today(), -2))
		run(RECORD_CLOSED, doc)
		self.assertIsNone(doc.save_count)


class TestDeleteJobOpeningClientScriptPatch(FrappeTestCase):
	def test_deletes_the_client_script_when_it_exists(self):
		from one_fm.patches.v15_0 import delete_job_opening_client_script as patch_module

		with patch.object(frappe.db, "exists", return_value=True), patch.object(frappe, "delete_doc") as delete_doc:
			patch_module.execute()
		self.assertEqual(delete_doc.call_args.args, ("Client Script", "Job Opening-Client"))

	def test_does_nothing_when_it_is_already_gone(self):
		from one_fm.patches.v15_0 import delete_job_opening_client_script as patch_module

		with patch.object(frappe.db, "exists", return_value=None), patch.object(frappe, "delete_doc") as delete_doc:
			patch_module.execute()
		delete_doc.assert_not_called()
