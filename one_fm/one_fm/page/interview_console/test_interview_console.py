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
			patch(f"{MODULE}.frappe.new_doc", return_value=interview),
		):
			interview_console._find_or_create_interview("HR-APP-TEST", None, "Cleared", "Security Guard")

		interview.submit.assert_called_once()
		self.assertTrue(interview.submitted_with_skip_flag)

	def test_existing_draft_interview_is_submitted_without_applicant_prompt(self):
		interview = make_interview_stub()
		latest = frappe._dict(name=interview.name, status="Pending", docstatus=0)
		with (
			patch(f"{MODULE}.frappe.get_list", return_value=[latest]),
			patch(f"{MODULE}.frappe.get_doc", return_value=interview),
		):
			interview_console._find_or_create_interview("HR-APP-TEST", None, "Rejected", "Security Guard")

		interview.submit.assert_called_once()
		self.assertTrue(interview.submitted_with_skip_flag)

	def test_under_review_interview_is_not_submitted(self):
		interview = make_interview_stub()
		with (
			patch(f"{MODULE}.frappe.get_list", return_value=[]),
			patch(f"{MODULE}.frappe.new_doc", return_value=interview),
		):
			interview_console._find_or_create_interview("HR-APP-TEST", None, "Under Review", "Security Guard")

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


class TestGetSavedFeedback(FrappeTestCase):
	def make_feedback_doc(self, scores, remarks):
		feedback_doc = MagicMock()
		rows = [frappe._dict(questions=question, score=score) for question, score in scores.items()]
		feedback_doc.get.side_effect = lambda field: {"interview_question_assessment": rows, "custom_remarks": remarks}.get(field)
		return feedback_doc

	def test_current_users_feedback_is_restored(self):
		feedbacks = [
			frappe._dict(name="FB-OTHER", interviewer="other@example.com"),
			frappe._dict(name="FB-MINE", interviewer=frappe.session.user),
		]
		mine = self.make_feedback_doc({"Grooming": 4, "English": 2}, "Good posture")
		with (
			patch(f"{MODULE}.frappe.get_list", return_value=feedbacks),
			patch(f"{MODULE}.frappe.get_doc", return_value=mine) as get_doc,
		):
			saved = interview_console._get_saved_feedback("HR-INT-TEST-0001")

		get_doc.assert_called_once_with("Interview Feedback", "FB-MINE")
		mine.check_permission.assert_called_once_with("read")
		self.assertEqual(saved["scores"], {"Grooming": 4, "English": 2})
		self.assertEqual(saved["remarks"], "Good posture")

	def test_no_feedback_returns_empty_scores(self):
		with patch(f"{MODULE}.frappe.get_list", return_value=[]):
			saved = interview_console._get_saved_feedback("HR-INT-TEST-0001")

		self.assertEqual(saved, {"scores": {}, "remarks": ""})

	def test_permission_error_is_raised(self):
		feedback_doc = self.make_feedback_doc({}, "")
		feedback_doc.check_permission.side_effect = frappe.PermissionError
		with (
			patch(f"{MODULE}.frappe.get_list", return_value=[frappe._dict(name="FB-X", interviewer="x@example.com")]),
			patch(f"{MODULE}.frappe.get_doc", return_value=feedback_doc),
			self.assertRaises(frappe.PermissionError),
		):
			interview_console._get_saved_feedback("HR-INT-TEST-0001")


def make_applicant(status="Open", hiring_method="Bulk Recruitment", custom_status=None):
	applicant = MagicMock()
	applicant.name = "HR-APP-TEST"
	applicant.applicant_name = "Test Candidate"
	applicant.status = status
	applicant.one_fm_hiring_method = hiring_method
	applicant.meta.has_field.return_value = True
	values = {"workflow_state": None, "one_fm_applicant_status": custom_status}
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
			interview_console._validate_decision("Accepted", None, [])

	def test_accept_with_unrated_question_is_refused(self):
		details = [{"question": "Grooming", "score": 4}, {"question": "English", "score": 0}]
		with self.assertRaises(frappe.ValidationError):
			interview_console._validate_decision("Accepted", "Security Guard Nepal", details)

	def test_reject_needs_no_full_rating(self):
		interview_console._validate_decision("Rejected", None, [])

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
			interview_console.save_interview_data("HR-APP-TEST", "0", "", "Replied", photo_data="data:image/jpeg;base64,AA==")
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


class TestWorkflowStatus(FrappeTestCase):
	def test_status_moves_through_a_workflow_transition(self):
		applicant = make_applicant()
		transition = frappe._dict(action="Accept", next_state="Accepted")
		with (
			patch(f"{MODULE}.get_transitions", return_value=[transition]),
			patch(f"{MODULE}.apply_workflow") as apply,
		):
			interview_console._apply_workflow_status(applicant, "Accepted")
		apply.assert_called_once_with(applicant, "Accept")

	def test_missing_transition_is_refused(self):
		with (
			patch(f"{MODULE}.get_transitions", return_value=[]),
			patch(f"{MODULE}.apply_workflow") as apply,
			self.assertRaises(frappe.ValidationError),
		):
			interview_console._apply_workflow_status(make_applicant(), "Accepted")
		apply.assert_not_called()

	def test_workflow_state_is_never_written_directly(self):
		applicant = make_applicant()
		applicant.workflow_state = "Open"
		with (
			patch(f"{MODULE}.frappe.db.get_value", return_value="Job Applicant Workflow"),
			patch(f"{MODULE}._apply_workflow_status") as apply_status,
			patch(f"{MODULE}.send_applicant_doc_magic_link"),
		):
			interview_console._update_applicant_status(applicant, "Rejected", None)
		self.assertEqual(applicant.workflow_state, "Open")
		apply_status.assert_called_once_with(applicant, "Rejected")

	def test_shortlisting_clears_an_earlier_hold_or_reject(self):
		for status in ("Hold", "Rejected"):
			applicant = make_applicant(status=status)
			with patch(f"{MODULE}.frappe.db.get_value", return_value=None):
				interview_console._update_applicant_status(applicant, "Shortlisted", None)
			self.assertEqual(applicant.status, "Open")
			self.assertEqual(applicant.one_fm_applicant_status, "Shortlisted")


class TestChangedDecision(FrappeTestCase):
	def test_changed_decision_reuses_the_submitted_interview(self):
		submitted = MagicMock(docstatus=1, interview_round="Round A")
		with (
			patch(f"{MODULE}.frappe.get_list", return_value=[frappe._dict(name="HR-INT-TEST", status="Cleared", docstatus=1)]),
			patch(f"{MODULE}.frappe.get_doc", return_value=submitted),
			patch(f"{MODULE}.frappe.new_doc") as new_doc,
			patch(f"{MODULE}.frappe.db.set_value") as set_value,
		):
			name = interview_console._find_or_create_interview("HR-APP-TEST", "Round A", "Rejected", "Security Guard")
		self.assertEqual(name, "HR-INT-TEST")
		new_doc.assert_not_called()
		self.assertEqual(set_value.call_args.args[2]["status"], "Rejected")
