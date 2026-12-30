import json
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.page.interview_console import interview_console

MODULE = "one_fm.one_fm.page.interview_console.interview_console"


def make_interview_stub(docstatus=0):
	interview = MagicMock()
	interview.name = "HR-INT-TEST-0001"
	interview.docstatus = docstatus
	interview.flags = frappe._dict()
	interview.interview_round = "Test Round"
	interview.submitted_with_skip_flag = None

	def record_submit():
		interview.submitted_with_skip_flag = interview.flags.get("skip_job_applicant_update")

	interview.submit.side_effect = record_submit
	return interview


class TestFindOrCreateInterview(FrappeTestCase):
	def test_new_cleared_interview_is_submitted_without_applicant_prompt(self):
		interview = make_interview_stub()
		with (
			patch(f"{MODULE}.frappe.get_list", return_value=[]),
			patch(f"{MODULE}.frappe.get_doc", return_value=frappe._dict(interviewers=[])),
			patch(f"{MODULE}.frappe.new_doc", return_value=interview),
		):
			interview_console._find_or_create_interview("HR-APP-TEST", "Test Round", "Cleared", "Security Guard")

		interview.submit.assert_called_once()
		self.assertTrue(interview.submitted_with_skip_flag)

	def test_existing_draft_interview_is_submitted_without_applicant_prompt(self):
		interview = make_interview_stub()
		latest = frappe._dict(name=interview.name, status="Pending", docstatus=0)
		with (
			patch(f"{MODULE}.frappe.get_list", return_value=[latest]),
			patch(f"{MODULE}.frappe.get_doc", return_value=interview),
		):
			interview_console._find_or_create_interview("HR-APP-TEST", "Test Round", "Rejected", "Security Guard")

		interview.submit.assert_called_once()
		self.assertTrue(interview.submitted_with_skip_flag)

	def test_under_review_interview_is_not_submitted(self):
		interview = make_interview_stub()
		with (
			patch(f"{MODULE}.frappe.get_list", return_value=[]),
			patch(f"{MODULE}.frappe.get_doc", return_value=frappe._dict(interviewers=[])),
			patch(f"{MODULE}.frappe.new_doc", return_value=interview),
		):
			interview_console._find_or_create_interview("HR-APP-TEST", "Test Round", "Under Review", "Security Guard")

		interview.submit.assert_not_called()


class TestInterviewOverrideSkipFlag(FrappeTestCase):
	def test_skip_flag_suppresses_job_applicant_prompt(self):
		from one_fm.overrides.interview import InterviewOverride

		interview = frappe.new_doc("Interview")
		interview.status = "Cleared"
		interview.job_applicant = "HR-APP-TEST"
		interview.flags.skip_job_applicant_update = True
		with (
			patch("one_fm.overrides.interview.frappe.publish_realtime") as publish_realtime,
			patch("one_fm.overrides.interview.frappe.msgprint") as msgprint,
		):
			InterviewOverride.show_job_applicant_update_dialog(interview)

		publish_realtime.assert_not_called()
		msgprint.assert_not_called()


ROUND_A = "Console Test Round A"
ROUND_B = "Console Test Round B"
ROUND_OTHER_ROLE = "Console Test Round Other Role"
ROLE = "Console Test Role"
OTHER_ROLE = "Console Test Other Role"
QUESTIONS = {"Grooming": 30, "English": 10}
FIRST_USER = "console.first@example.com"
SECOND_USER = "console.second@example.com"
APPLICANT = "HR-APP-CONSOLE-TEST"


class TestSavedInterviews(FrappeTestCase):
	"""Saves and reads real interviews, so round, interviewer and score mix-ups show up."""

	def setUp(self):
		for user in (FIRST_USER, SECOND_USER):
			if not frappe.db.exists("User", user):
				frappe.get_doc({"doctype": "User", "email": user, "first_name": user.split("@")[0], "send_welcome_email": 0}).insert()
			frappe.get_doc("User", user).add_roles("Interviewer", "Recruiter")
		for role in (ROLE, OTHER_ROLE):
			if not frappe.db.exists("Designation", role):
				frappe.new_doc("Designation", designation_name=role, name=role).db_insert()
		self.make_round(ROUND_A, ROLE)
		self.make_round(ROUND_B, ROLE)
		self.make_round(ROUND_OTHER_ROLE, OTHER_ROLE)
		self.make_applicant()
		self.status_update = self.enterContext(patch(f"{MODULE}._update_applicant_status"))
		frappe.set_user(FIRST_USER)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def make_round(self, name, designation):
		round_doc = frappe.new_doc("Interview Round", round_name=name, designation=designation)
		round_doc.name = name
		for user in (FIRST_USER, SECOND_USER):
			round_doc.append("interviewers", {"user": user})
		for question, weight in QUESTIONS.items():
			round_doc.append("interview_question", {"questions": question, "weight": weight, "category": "General"})
		round_doc.db_insert()
		for row in round_doc.get_all_children():
			row.parent = name
			row.db_insert()

	def make_applicant(self):
		applicant = frappe.new_doc("Job Applicant")
		applicant.update({
			"applicant_name": "Console Test",
			"status": "Open",
			"designation": ROLE,
			"one_fm_hiring_method": "Bulk Recruitment",
		})
		applicant.name = APPLICANT
		applicant.db_insert()

	def save(self, interview_round, scores, status="Replied", **kwargs):
		detail = json.dumps([{"question": q, "score": score} for q, score in scores.items()])
		return interview_console.save_interview_data(
			APPLICANT, kwargs.pop("remarks", ""), status, scores_detail=detail, interview_round=interview_round, **kwargs
		)

	def test_an_earlier_round_reopens_with_its_own_ratings(self):
		self.save(ROUND_A, {"Grooming": 4, "English": 2})
		self.save(ROUND_B, {"Grooming": 5, "English": 5})

		data = interview_console.get_applicant_data(APPLICANT, ROUND_A)

		self.assertEqual(data["saved_scores"], [4, 2])
		self.assertEqual(data["score"], 70)

	def test_saving_an_earlier_round_keeps_the_other_rounds_score_out(self):
		self.save(ROUND_A, {"Grooming": 4, "English": 2})
		self.save(ROUND_B, {"Grooming": 5, "English": 5})

		self.assertEqual(self.save(ROUND_A, {"Grooming": 4, "English": 3}), {"score": 75})
		score = frappe.db.get_value("Interview", {"job_applicant": APPLICANT, "interview_round": ROUND_A}, "total_interview_score")
		self.assertEqual(score, 75)

	def test_another_interviewers_ratings_are_shown_but_not_prefilled(self):
		self.save(ROUND_A, {"Grooming": 4, "English": 2}, remarks="Good posture")
		frappe.set_user(SECOND_USER)

		data = interview_console.get_applicant_data(APPLICANT)

		self.assertEqual(data["saved_scores"], [])
		self.assertEqual(data["remarks"], "")
		self.assertEqual(len(data["other_feedback"]), 1)
		self.assertEqual(data["other_feedback"][0]["interviewer"], FIRST_USER)
		self.assertEqual(data["other_feedback"][0]["scores"], [4, 2])
		self.assertEqual(data["other_feedback"][0]["remarks"], "Good posture")

	def test_others_ratings_stay_visible_after_the_round_questions_change(self):
		self.save(ROUND_A, {"Grooming": 4, "English": 2})
		frappe.db.set_value("Interview Questions", {"parent": ROUND_A, "questions": "Grooming"}, "questions", "Appearance")
		frappe.clear_document_cache("Interview Round", ROUND_A)
		frappe.set_user(SECOND_USER)

		ratings = interview_console.get_applicant_data(APPLICANT)["other_feedback"][0]["ratings"]

		self.assertEqual(ratings, [{"question": "Grooming", "score": 4}, {"question": "English", "score": 2}])

	def test_remarks_without_ratings_do_not_lower_the_average(self):
		self.save(ROUND_A, {"Grooming": 5, "English": 5})
		frappe.set_user(SECOND_USER)

		self.assertEqual(self.save(ROUND_A, {}, remarks="Agree"), {"score": 100})

	def test_a_decision_without_own_ratings_adds_no_feedback(self):
		self.save(ROUND_A, {"Grooming": 5, "English": 5})
		frappe.set_user(SECOND_USER)

		self.save(ROUND_A, {}, status="Accepted", is_decision=1)

		self.assertFalse(frappe.db.exists("Interview Feedback", {"job_applicant": APPLICANT, "interviewer": SECOND_USER}))

	def test_draft_interview_of_the_old_role_is_not_reopened_after_an_erf_change(self):
		self.save(ROUND_A, {"Grooming": 4, "English": 2})
		frappe.db.set_value("Job Applicant", APPLICANT, "designation", OTHER_ROLE)

		self.assertIsNone(interview_console.get_applicant_data(APPLICANT)["interview_round"])

		self.save(ROUND_OTHER_ROLE, {"Grooming": 3, "English": 3})
		self.assertEqual(interview_console.get_applicant_data(APPLICANT)["interview_round"], ROUND_OTHER_ROLE)
		self.assertTrue(frappe.db.exists("Interview", {"job_applicant": APPLICANT, "interview_round": ROUND_A, "docstatus": 0}))

	def test_applicant_without_a_round_can_still_be_rejected(self):
		interview_console.save_interview_data(APPLICANT, "", "Rejected", is_decision=1)

		self.assertEqual(self.status_update.call_args.args[1], "Rejected")
		self.assertFalse(frappe.db.exists("Interview", {"job_applicant": APPLICANT}))

	def test_shortlisted_applicant_is_rated_step_by_step_in_a_second_round(self):
		self.save(ROUND_A, {"Grooming": 4, "English": 2}, status="Shortlisted", is_decision=1)
		frappe.db.set_value("Job Applicant", APPLICANT, "one_fm_applicant_status", "Shortlisted")

		self.save(ROUND_B, {"Grooming": 4}, status="Shortlisted")

		second = frappe.db.get_value("Interview", {"job_applicant": APPLICANT, "interview_round": ROUND_B}, ["status", "docstatus"])
		self.assertEqual(second, ("Under Review", 0))
		with self.assertRaises(frappe.ValidationError):
			self.save(ROUND_B, {"Grooming": 4}, status="Shortlisted", is_decision=1)

	def test_autosave_keeps_the_status_of_a_submitted_interview(self):
		self.save(ROUND_A, {"Grooming": 4, "English": 2}, status="Shortlisted", is_decision=1)
		frappe.db.set_value("Job Applicant", APPLICANT, "one_fm_applicant_status", "Shortlisted")

		self.save(ROUND_A, {"Grooming": 4}, status="Shortlisted", remarks="Called back")

		self.assertEqual(frappe.db.get_value("Interview", {"job_applicant": APPLICANT}, "status"), "Cleared")

	def test_a_new_shortlist_needs_full_ratings_even_without_the_decision_flag(self):
		with self.assertRaises(frappe.ValidationError):
			self.save(ROUND_A, {"Grooming": 5}, status="Shortlisted")

	def test_sending_one_question_does_not_pass_as_a_full_rating(self):
		with self.assertRaises(frappe.ValidationError):
			self.save(ROUND_A, {"Grooming": 5}, status="Accepted", is_decision=1)

	def test_sent_weights_are_ignored(self):
		detail = json.dumps([{"question": "Grooming", "score": 1, "weight": 0}, {"question": "English", "score": 5, "weight": 100}])

		result = interview_console.save_interview_data(APPLICANT, "", "Replied", scores_detail=detail, interview_round=ROUND_A)

		self.assertEqual(result, {"score": 40})

	def test_a_question_from_outside_the_round_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.save(ROUND_A, {"Invented": 5})


class TestConsoleAccess(FrappeTestCase):
	def test_user_without_a_console_role_is_refused_everywhere(self):
		calls = (
			lambda: interview_console.get_applicant_data("HR-APP-TEST"),
			lambda: interview_console.get_applicant_list(),
			lambda: interview_console.save_interview_data("HR-APP-TEST", "", "Open"),
			lambda: interview_console.clear_interview_data("HR-APP-TEST"),
		)
		with patch(f"{MODULE}.frappe.get_roles", return_value=["Employee"]):
			for call in calls:
				with self.assertRaises(frappe.PermissionError):
					call()

	def test_applicant_permission_is_checked(self):
		applicant = make_applicant()
		applicant.check_permission.side_effect = frappe.PermissionError
		with patch(f"{MODULE}.frappe.get_doc", return_value=applicant), self.assertRaises(frappe.PermissionError):
			interview_console._get_console_applicant("HR-APP-TEST", "write")
		applicant.check_permission.assert_called_once_with("write")

	def test_changing_the_erf_needs_the_erf_changer_role(self):
		from one_fm.overrides.job_applicant import change_applicant_erf

		# frappe.only_for lets everyone through while in_test is set
		with (
			patch.dict(frappe.local.flags, in_test=False),
			patch.dict(frappe.local.session, user=FIRST_USER),
			patch("frappe.get_roles", return_value=["Recruiter"]),
			self.assertRaises(frappe.PermissionError),
		):
			change_applicant_erf("HR-APP-TEST", "ERF-1", "ERF-2")


def make_applicant(status="Open", hiring_method="Bulk Recruitment", custom_status=None):
	applicant = MagicMock()
	applicant.name = "HR-APP-TEST"
	applicant.applicant_name = "Test Candidate"
	applicant.status = status
	applicant.one_fm_hiring_method = hiring_method
	applicant.meta.has_field.return_value = True
	values = {"one_fm_applicant_status": custom_status}
	applicant.get.side_effect = lambda field: values.get(field)
	return applicant


class TestWeightedScore(FrappeTestCase):
	def test_weights_decide_the_score(self):
		details = [
			{"question": "Grooming", "score": 5, "weight": 30},
			{"question": "English", "score": 1, "weight": 10},
		]
		# (5/5 * 30 + 1/5 * 10) / 40 = 0.8
		self.assertEqual(interview_console._weighted_score(details), 80)

	def test_unweighted_questions_average_the_answered_ones(self):
		details = [
			{"question": "Grooming", "score": 4, "weight": 0},
			{"question": "English", "score": 0, "weight": 0},
		]
		self.assertEqual(interview_console._weighted_score(details), 80)

	def test_half_points_round_up_like_the_browser(self):
		details = [{"question": "Grooming", "score": 5, "weight": 5}, {"question": "English", "score": 0, "weight": 3}]
		# 5/8 = 62.5 rounds to 63 as Math.round does
		self.assertEqual(interview_console._weighted_score(details), 63)


class TestScoresValidation(FrappeTestCase):
	def test_malformed_json_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			interview_console._parse_scores_detail("{not json")

	def test_out_of_range_score_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			interview_console._parse_scores_detail('[{"question": "Grooming", "score": 7}]')

	def test_accept_without_round_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			interview_console._validate_decision("Accepted", [], False)

	def test_accept_with_unrated_question_is_refused(self):
		details = [{"question": "Grooming", "score": 4}, {"question": "English", "score": 0}]
		with self.assertRaises(frappe.ValidationError):
			interview_console._validate_decision("Accepted", details, True)

	def test_reject_needs_no_full_rating(self):
		interview_console._validate_decision("Rejected", [], False)

	def test_height_out_of_range_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			interview_console._validate_height("300")
		self.assertIsNone(interview_console._validate_height(""))
		self.assertEqual(interview_console._validate_height("172"), 172)


class TestApplicantGuards(FrappeTestCase):
	def test_non_bulk_applicant_is_refused(self):
		with patch(f"{MODULE}.frappe.get_doc", return_value=make_applicant(hiring_method="Direct")):
			with self.assertRaises(frappe.PermissionError):
				interview_console._get_console_applicant("HR-APP-TEST")

	def test_accepted_applicant_is_locked(self):
		with patch(f"{MODULE}.frappe.db.exists", return_value=None):
			self.assertTrue(interview_console._is_locked(make_applicant(status="Accepted")))
			self.assertFalse(interview_console._is_locked(make_applicant(custom_status="Shortlisted")))

	def test_only_an_issued_job_offer_locks(self):
		def offer_exists(docstatus):
			return lambda doctype, filters: "HR-OFF-TEST" if filters["docstatus"] == docstatus else None

		with patch(f"{MODULE}.frappe.db.exists", side_effect=offer_exists(1)):
			self.assertTrue(interview_console._is_locked(make_applicant()))
		with patch(f"{MODULE}.frappe.db.exists", side_effect=offer_exists(0)):
			self.assertFalse(interview_console._is_locked(make_applicant(custom_status="Shortlisted")))

	def test_a_decision_shows_over_an_earlier_shortlist(self):
		for status in ("Accepted", "Rejected", "Hold"):
			applicant = make_applicant(status=status, custom_status="Shortlisted")
			self.assertEqual(interview_console._get_effective_status(applicant), status)

	def test_save_is_refused_for_locked_applicant(self):
		with (
			patch(f"{MODULE}._check_console_access"),
			patch(f"{MODULE}._get_console_applicant", return_value=make_applicant(status="Accepted")),
			patch(f"{MODULE}._save_applicant_photo") as save_photo,
			self.assertRaises(frappe.ValidationError),
		):
			interview_console.save_interview_data("HR-APP-TEST", "", "Replied", photo_data="data:image/jpeg;base64,AA==")
		save_photo.assert_not_called()

	def test_interviewer_cannot_reset(self):
		with (
			patch(f"{MODULE}.frappe.get_roles", return_value=["Interviewer"]),
			self.assertRaises(frappe.PermissionError),
		):
			interview_console.clear_interview_data("HR-APP-TEST")

	def test_reset_is_refused_for_locked_applicant(self):
		with (
			patch(f"{MODULE}.frappe.get_roles", return_value=["Recruiter"]),
			patch(f"{MODULE}._get_console_applicant", return_value=make_applicant(status="Accepted")),
			patch(f"{MODULE}.frappe.delete_doc") as delete_doc,
			self.assertRaises(frappe.ValidationError),
		):
			interview_console.clear_interview_data("HR-APP-TEST")
		delete_doc.assert_not_called()


class TestApplicantStatus(FrappeTestCase):
	def test_shortlisting_clears_an_earlier_hold_or_reject(self):
		for status in ("Hold", "Rejected"):
			applicant = make_applicant(status=status)
			interview_console._update_applicant_status(applicant, "Shortlisted", None)
			self.assertEqual(applicant.status, "Open")
			self.assertEqual(applicant.one_fm_applicant_status, "Shortlisted")


class TestChangedDecision(FrappeTestCase):
	def test_changed_decision_reuses_the_submitted_interview(self):
		submitted = make_interview_stub(docstatus=1)
		with (
			patch(f"{MODULE}.frappe.get_list", return_value=[frappe._dict(name=submitted.name, status="Cleared", docstatus=1)]),
			patch(f"{MODULE}.frappe.get_doc", return_value=submitted),
			patch(f"{MODULE}.frappe.new_doc") as new_doc,
			patch(f"{MODULE}.frappe.db.set_value") as set_value,
		):
			name = interview_console._find_or_create_interview("HR-APP-TEST", "Round A", "Rejected", "Security Guard")
		self.assertEqual(name, submitted.name)
		new_doc.assert_not_called()
		self.assertEqual(set_value.call_args.args[2]["status"], "Rejected")
