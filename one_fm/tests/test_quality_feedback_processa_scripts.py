# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts of the Quality Feedback Lifecycle process.

Create Schedule is a rule script the Employee Uniform button runs; the others are map steps.
The scripts live on the site and move between sites with the process export, so their bodies
are mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted from
the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, flt, getdate

SITE_RULES = "one_fm.one_fm.processa_rules.site_rules"

SCRIPTS = {
	"Quality Feedback - Create Schedule": """# Rule script with no map step. The Employee Uniform "Quality Feedback" button runs
# create_quality_feedbacks through processa_rules.site_rules.
# One Quality Feedback per stage of the template's Feedback Schedule, due the stage's
# "days after issuance" after the uniform was issued. An existing one is not made twice.
def create_quality_feedbacks(employee_uniform, selected_feedbacks):
	uniform = frappe.get_doc("Employee Uniform", employee_uniform)
	if not selected_feedbacks:
		return []
	if isinstance(selected_feedbacks, str):
		selected_feedbacks = frappe.parse_json(selected_feedbacks)

	created = []
	for row in selected_feedbacks:
		template = row.get("quality_feedback_template")
		if not template:
			continue
		schedule = frappe.db.get_value("Quality Feedback Template", template, "custom_feedback_schedule")
		if not schedule:
			continue
		stages = frappe.get_all("Feedback Schedule Item", filters={"parent": schedule}, fields=["name", "days_after_issuance"])
		for stage in stages:
			if frappe.db.exists("Quality Feedback", {
				"template": template,
				"custom_feedback_schedule_stage": stage.name,
				"custom_employee": uniform.employee,
				"custom_item_code": row.get("item_code"),
			}):
				continue
			feedback = frappe.new_doc("Quality Feedback")
			feedback.template = template
			feedback.document_name = frappe.session.user
			feedback.custom_feedback_schedule_stage = stage.name
			feedback.custom_issued_on = uniform.issued_on
			feedback.custom_feedback_due_on = frappe.utils.add_days(uniform.issued_on or frappe.utils.today(), stage.days_after_issuance or 0)
			feedback.custom_employee = uniform.employee
			feedback.employee_uniform = uniform.name
			feedback.custom_item_code = row.get("item_code")
			feedback.custom_item_name = row.get("item_name")
			feedback.custom_quantity = row.get("quantity")
			feedback.custom_item_type = row.get("item_type")
			feedback.custom_version_no = row.get("version_no") or row.get("feedback_template_version")
			feedback.insert()
			created.append(feedback.name)
	return created
""",
	"Quality Feedback - Set Reminder Time": """# The feedback link goes out at 07:30 on the due date, the time of the old daily reminder job.
# A due date already passed sends it at once.
due_on = doc.get("custom_feedback_due_on")
if due_on:
	result["remind_at"] = f"{due_on}T07:30:00"
else:
	result["remind_at"] = frappe.utils.now_datetime().strftime("%Y-%m-%dT%H:%M:%S")
result["link_sent"] = False
""",
	"Quality Feedback - Check Complete": """# Feedback is complete when every question with a rating scale has an answer and the feedback
# text is filled. When damage was noticed, the damage description and photo are needed too.
# These are the checks the feedback page makes before it sends the answers.
def feedback_complete(feedback):
	questions = [row for row in feedback.get("parameters") or [] if row.get("custom_rating_scale_name")]
	if not questions or any(not row.get("custom_rating_option") for row in questions):
		return False
	if not feedback.get("custom_feedback"):
		return False
	if feedback.get("custom_noticed_damage") == "Yes":
		return bool(feedback.get("custom_damage_description") and feedback.get("custom_damage_attachment"))
	return True


result["feedback_complete"] = feedback_complete(frappe.get_doc("Quality Feedback", context_docname))
""",
	"Quality Feedback - Send Feedback Link": """# Send the feedback page link to the employee's mobile app (was the daily 07:30 reminder job),
# and give the employee the Fill Feedback task.
from one_fm.overrides.quality_feedback import get_quality_feedback_magic_link_url
from one_fm.utils import send_push_notification

employee = frappe.db.get_value("Employee", doc.custom_employee, ["employee_id", "user_id"], as_dict=True) or frappe._dict()
url = get_quality_feedback_magic_link_url(context_docname)
if url:
	send_push_notification(employee.employee_id, "Quality Feedback", "Please submit your quality feedback", {"url": url})

result["link_sent"] = True
result["assigned_user"] = employee.user_id or ""
""",
	"Quality Feedback - Rename Damage Attachment": r"""# Name the damage photo <employee>_<template>_<NNN>.<ext>, as the feedback page did.
# Running it again keeps the same name.
url = doc.get("custom_damage_attachment")
attachment = frappe.db.get_value("File", {"file_url": url}, ["name", "file_name"], as_dict=True) if url else None
new_name = None

if attachment and doc.get("custom_employee") and doc.get("template"):
	template = doc.template.replace(" ", "_").replace("/", "_").replace("\\", "_")
	old_name = attachment.file_name or ""
	extension = "." + old_name.rsplit(".", 1)[1] if "." in old_name else ""
	counter = 1
	new_name = f"{doc.custom_employee}_{template}_{counter:03d}{extension}"
	while frappe.db.exists("File", {"file_name": new_name, "name": ["!=", attachment.name]}):
		counter += 1
		new_name = f"{doc.custom_employee}_{template}_{counter:03d}{extension}"
	if new_name != old_name:
		frappe.db.set_value("File", attachment.name, "file_name", new_name)

result["damage_attachment_name"] = new_name
""",
	"Quality Feedback - Expire Feedback Links": """# Close every feedback link of this record once the feedback is in.
links = frappe.get_all(
	"Magic Link",
	filters={
		"reference_doctype": "Quality Feedback",
		"reference_docname": context_docname,
		"link_for": "Quality Feedback",
		"expired": 0,
	},
	pluck="name",
)
for link in links:
	frappe.db.set_value("Magic Link", link, {"expired": 1, "expired_on": frappe.utils.now_datetime()})

result["expired_links"] = len(links)
""",
	"Quality Feedback - Calculate Score": """# Quality score: for each answered question, its rating score divided by the sum of all scores on
# its rating scale, times 100. The score is the average over those questions, 2 decimals.
# The Quality Feedback form also runs quality_score on every save.
def quality_score(feedback):
	total = 0.0
	counted = 0
	for row in feedback.get("parameters") or []:
		if not row.get("custom_rating_scale_name"):
			continue
		scores = frappe.get_all("Rating Scale Item", filters={"parent": row.custom_rating_scale_name}, pluck="rating_score")
		scale_total = sum(frappe.utils.flt(score) for score in scores)
		if not scale_total:
			continue
		total += frappe.utils.flt(row.get("custom_rating_score")) / scale_total * 100
		counted += 1
	if not counted:
		return 0.0
	return frappe.utils.flt(total / counted, 2)


if bpmn_id:
	frappe.db.set_value(
		"Quality Feedback", context_docname, "custom_quality_score_percentage", quality_score(frappe.get_doc("Quality Feedback", context_docname))
	)
""",
}


def run(script_name, doc=None, context_docname=None, bpmn_id="step", **task_data):
	"""Run a script the way the Processa engine does and return its namespace."""
	namespace = {
		"frappe": frappe,
		"_": frappe._,
		"doc": doc if doc is not None else frappe._dict(),
		"task_data": task_data,
		"result": {},
		"context_doctype": "Quality Feedback",
		"context_docname": context_docname,
		"bpmn_id": bpmn_id,
	}
	exec(SCRIPTS[script_name], namespace)
	return namespace


def old_quality_score(parameters):
	"""calculate_quality_score_percentage as it was in QualityFeedbackOverride, the reference."""
	if not parameters:
		return 0.0
	quality_score_percentage = 0.0
	valid_parameters = 0
	for parameter in parameters:
		if not parameter.custom_rating_scale_name:
			continue
		rating_scale_items = frappe.get_all(
			"Rating Scale Item", filters={"parent": parameter.custom_rating_scale_name}, fields=["rating_score"]
		)
		if not rating_scale_items:
			continue
		total_rating_score = sum([flt(item.get("rating_score") or 0) for item in rating_scale_items])
		if total_rating_score == 0:
			continue
		quality_score_percentage += (flt(parameter.custom_rating_score or 0) / total_rating_score) * 100
		valid_parameters += 1
	if valid_parameters == 0:
		return 0.0
	return flt(quality_score_percentage / valid_parameters, precision=2)


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestCreateSchedule(FrappeTestCase):
	def test_one_feedback_per_stage_and_none_twice(self):
		template = frappe.db.get_value(
			"Quality Feedback Template", {"custom_feedback_schedule": ["is", "set"]}, ["name", "custom_feedback_schedule"], as_dict=True
		)
		uniform = frappe.db.get_value(
			"Employee Uniform", {"employee": ["is", "set"], "issued_on": ["is", "set"]}, ["name", "employee", "issued_on"], as_dict=True
		)
		if not template or not uniform:
			self.skipTest("Needs a Quality Feedback Template with a Feedback Schedule and an issued Employee Uniform")
		stages = frappe.get_all(
			"Feedback Schedule Item", filters={"parent": template.custom_feedback_schedule}, fields=["name", "days_after_issuance"]
		)
		if not stages:
			self.skipTest("The Feedback Schedule has no stages")
		item_code = "QF-TEST-ITEM-" + frappe.generate_hash(length=6)
		rows = [
			{"quality_feedback_template": template.name, "item_code": item_code, "item_name": "Test", "quantity": 1},
			{"quality_feedback_template": "No Such Template " + frappe.generate_hash(length=6), "item_code": item_code},
		]

		with patch(SITE_RULES, return_value={"quality_score": lambda feedback: 0.0}):
			create = run("Quality Feedback - Create Schedule")["create_quality_feedbacks"]
			created = create(uniform.name, frappe.as_json(rows))
			self.assertEqual(create(uniform.name, rows), [])

		self.assertEqual(len(created), len(stages))
		due = {s.name: getdate(add_days(uniform.issued_on, s.days_after_issuance or 0)) for s in stages}
		for name in created:
			feedback = frappe.db.get_value(
				"Quality Feedback", name,
				["custom_feedback_schedule_stage", "custom_feedback_due_on", "employee_uniform", "custom_employee"], as_dict=True,
			)
			self.assertEqual(getdate(feedback.custom_feedback_due_on), due[feedback.custom_feedback_schedule_stage])
			self.assertEqual(feedback.employee_uniform, uniform.name)
			self.assertEqual(feedback.custom_employee, uniform.employee)


class TestSetReminderTime(FrappeTestCase):
	def test_reminder_is_at_0730_on_the_due_date(self):
		result = run("Quality Feedback - Set Reminder Time", frappe._dict(custom_feedback_due_on="2027-01-10"))["result"]
		self.assertEqual(result, {"remind_at": "2027-01-10T07:30:00", "link_sent": False})

	def test_no_due_date_reminds_now(self):
		result = run("Quality Feedback - Set Reminder Time", frappe._dict())["result"]
		self.assertTrue(result["remind_at"].startswith(frappe.utils.nowdate()))


class TestCheckComplete(FrappeTestCase):
	def feedback(self, **values):
		feedback = frappe._dict(
			parameters=[
				frappe._dict(custom_rating_scale_name="Scale", custom_rating_option="Good"),
				frappe._dict(custom_rating_scale_name=None, custom_rating_option=None),
			],
			custom_feedback="Fine",
			custom_noticed_damage="No",
		)
		feedback.update(values)
		return feedback

	def complete(self, feedback):
		with patch("frappe.get_doc", return_value=feedback):
			return run("Quality Feedback - Check Complete", context_docname="QA-FB-TEST")["result"]["feedback_complete"]

	def test_all_rated_with_feedback_is_complete(self):
		self.assertTrue(self.complete(self.feedback()))

	def test_missing_rating_feedback_or_damage_photo_is_not_complete(self):
		missing_rating = self.feedback()
		missing_rating.parameters[0].custom_rating_option = None
		self.assertFalse(self.complete(missing_rating))
		self.assertFalse(self.complete(self.feedback(custom_feedback=None)))
		self.assertFalse(self.complete(self.feedback(custom_noticed_damage="Yes", custom_damage_description="Torn")))
		self.assertTrue(
			self.complete(self.feedback(custom_noticed_damage="Yes", custom_damage_description="Torn", custom_damage_attachment="/files/a.jpg"))
		)


class TestSendFeedbackLink(FrappeTestCase):
	def test_the_link_is_pushed_and_the_task_goes_to_the_employee(self):
		employee = frappe.db.get_value("Employee", {"user_id": ["is", "set"]}, ["name", "employee_id", "user_id"], as_dict=True)
		if not employee:
			self.skipTest("Needs an Employee with a user")
		with patch("one_fm.overrides.quality_feedback.get_quality_feedback_magic_link_url", return_value="https://x/qf") as url, \
				patch("one_fm.utils.send_push_notification") as push:
			result = run("Quality Feedback - Send Feedback Link", frappe._dict(custom_employee=employee.name), context_docname="QA-FB-TEST")["result"]
		url.assert_called_once_with("QA-FB-TEST")
		push.assert_called_once_with(employee.employee_id, "Quality Feedback", "Please submit your quality feedback", {"url": "https://x/qf"})
		self.assertEqual(result, {"link_sent": True, "assigned_user": employee.user_id})


class TestRenameDamageAttachment(FrappeTestCase):
	def file(self, file_name):
		file = frappe.get_doc({
			"doctype": "File", "name": frappe.generate_hash(length=10), "file_name": file_name,
			"file_url": "/files/" + frappe.generate_hash(length=8) + "_" + file_name,
		})
		file.db_insert()
		return file

	def rename(self, file):
		doc = frappe._dict(custom_damage_attachment=file.file_url, custom_employee="EMP-QF-TEST", template="Tactical Vest/V3")
		run("Quality Feedback - Rename Damage Attachment", doc)
		return frappe.db.get_value("File", file.name, "file_name")

	def test_names_clash_and_rerun(self):
		first = self.file("photo.jpg")
		self.assertEqual(self.rename(first), "EMP-QF-TEST_Tactical_Vest_V3_001.jpg")
		self.assertEqual(self.rename(first), "EMP-QF-TEST_Tactical_Vest_V3_001.jpg")
		second = self.file("other.jpg")
		self.assertEqual(self.rename(second), "EMP-QF-TEST_Tactical_Vest_V3_002.jpg")


class TestExpireFeedbackLinks(FrappeTestCase):
	def link(self, docname):
		link = frappe.get_doc({
			"doctype": "Magic Link", "name": "ML-QF-TEST-" + frappe.generate_hash(length=8),
			"reference_doctype": "Quality Feedback", "reference_docname": docname, "link_for": "Quality Feedback",
		})
		link.db_insert()
		return link.name

	def test_every_open_link_of_the_record_expires(self):
		mine = [self.link("QA-FB-TEST-1"), self.link("QA-FB-TEST-1")]
		other = self.link("QA-FB-TEST-2")
		result = run("Quality Feedback - Expire Feedback Links", context_docname="QA-FB-TEST-1")["result"]
		self.assertEqual(result["expired_links"], 2)
		for name in mine:
			self.assertEqual(frappe.db.get_value("Magic Link", name, "expired"), 1)
		self.assertEqual(frappe.db.get_value("Magic Link", other, "expired"), 0)


class TestCalculateScore(FrappeTestCase):
	SCALES = {"Scale A": [1, 2, 3, 4, 5], "Scale B": [0, 10]}

	def get_all(self, doctype, filters=None, fields=None, pluck=None, **kwargs):
		scores = self.SCALES.get(filters["parent"], [])
		if pluck:
			return scores
		return [frappe._dict(rating_score=s) for s in scores]

	def test_same_numbers_as_the_old_method(self):
		parameters = [
			frappe._dict(custom_rating_scale_name="Scale A", custom_rating_score=4),
			frappe._dict(custom_rating_scale_name="Scale B", custom_rating_score=7),
			frappe._dict(custom_rating_scale_name=None, custom_rating_score=3),
		]
		with patch("frappe.get_all", side_effect=self.get_all):
			quality_score = run("Quality Feedback - Calculate Score", bpmn_id="")["quality_score"]
			new = quality_score(frappe._dict(parameters=parameters))
			old = old_quality_score(parameters)
		self.assertEqual(new, old)
		self.assertEqual(new, flt((4 / 15 * 100 + 7 / 10 * 100) / 2, 2))

	def test_no_rated_rows_scores_zero(self):
		quality_score = run("Quality Feedback - Calculate Score", bpmn_id="")["quality_score"]
		self.assertEqual(quality_score(frappe._dict(parameters=[])), 0.0)
		self.assertEqual(quality_score(frappe._dict(parameters=[frappe._dict(custom_rating_scale_name=None)])), 0.0)

	def test_as_a_map_step_it_stores_the_score(self):
		feedback = frappe._dict(parameters=[frappe._dict(custom_rating_scale_name="Scale A", custom_rating_score=5)])
		with patch("frappe.get_all", side_effect=self.get_all), patch("frappe.get_doc", return_value=feedback), \
				patch("frappe.db.set_value") as set_value:
			run("Quality Feedback - Calculate Score", context_docname="QA-FB-TEST")
		set_value.assert_called_once_with("Quality Feedback", "QA-FB-TEST", "custom_quality_score_percentage", flt(5 / 15 * 100, 2))
