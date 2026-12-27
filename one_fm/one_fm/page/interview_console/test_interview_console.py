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


class TestCityFilter(FrappeTestCase):
	def get_filters(self, valid_fields, **kwargs):
		with (
			patch(f"{MODULE}._check_console_access"),
			patch(f"{MODULE}.get_valid_fields", return_value=valid_fields),
			patch(f"{MODULE}.frappe.get_list", return_value=[]) as get_list,
		):
			self.assertEqual(interview_console.get_applicant_list("Bulk Recruitment", **kwargs), [])
		return get_list.call_args.kwargs if get_list.called else None

	def test_only_the_chosen_city_is_listed(self):
		query = self.get_filters(["one_fm_hiring_method", "interview_city"], city="Jhapa")

		self.assertEqual(query["filters"], {"one_fm_hiring_method": "Bulk Recruitment", "interview_city": "Jhapa"})

	def test_no_city_shows_everyone(self):
		self.assertNotIn("interview_city", self.get_filters(["one_fm_hiring_method", "interview_city"])["filters"])

	def test_city_never_shows_everyone_when_the_field_is_missing(self):
		self.assertIsNone(self.get_filters(["one_fm_hiring_method"], city="Jhapa"))

	def get_cities(self, plans, openings, can_read_plans=True):
		meta = MagicMock()
		meta.has_field.return_value = True
		with (
			patch(f"{MODULE}._check_console_access"),
			patch(f"{MODULE}.frappe.get_meta", return_value=meta),
			patch(f"{MODULE}.frappe.has_permission", return_value=can_read_plans),
			patch(f"{MODULE}.frappe.get_list", side_effect=[plans, openings]) as get_list,
		):
			return interview_console.get_interview_cities(), get_list.call_args_list

	def test_each_city_of_an_active_plan_is_offered_once(self):
		jhapa = frappe._dict(interview_city="Jhapa", interview_country="Nepal")
		nairobi = frappe._dict(interview_city="Nairobi", interview_country="Kenya")
		cities, queries = self.get_cities(["PLAN-1"], [jhapa, nairobi, jhapa])

		self.assertEqual(cities, [{"city": "Jhapa", "label": "Jhapa, Nepal"}, {"city": "Nairobi", "label": "Nairobi, Kenya"}])
		self.assertEqual(queries[0].kwargs["filters"]["workflow_state"], ["not in", ["Completed", "Cancelled"]])
		self.assertEqual(queries[1].kwargs["filters"]["recruitment_plan"], ["in", ["PLAN-1"]])

	def test_no_active_plan_offers_no_city(self):
		self.assertEqual(self.get_cities([], [])[0], [])

	def test_user_who_cannot_read_plans_is_offered_no_city(self):
		self.assertEqual(self.get_cities(["PLAN-1"], [], can_read_plans=False), ([], []))

	def test_user_without_a_console_role_is_refused(self):
		with patch(f"{MODULE}.frappe.get_roles", return_value=["Employee"]), self.assertRaises(frappe.PermissionError):
			interview_console.get_interview_cities()


class TestChangeErfKeepsTheCity(FrappeTestCase):
	def find_opening(self, applicant, openings, has_field=True):
		from one_fm.overrides.job_applicant import _get_job_opening_for_erf

		meta = MagicMock()
		meta.has_field.return_value = has_field
		with (
			patch("one_fm.overrides.job_applicant.frappe.get_meta", return_value=meta),
			patch("one_fm.overrides.job_applicant.frappe.db.get_value", side_effect=openings) as get_value,
		):
			return _get_job_opening_for_erf(applicant, "ERF-2"), get_value.call_args.args[1]

	def test_applicant_moves_to_the_opening_of_the_same_plan_and_city(self):
		applicant = frappe._dict(recruitment_plan="PLAN-1", interview_city="Jhapa", interview_country="Nepal")
		opening, filters = self.find_opening(applicant, ["OPN-JHAPA"])

		self.assertEqual(opening, "OPN-JHAPA")
		self.assertEqual(filters, {"one_fm_erf": "ERF-2", "recruitment_plan": "PLAN-1", "interview_city": "Jhapa", "interview_country": "Nepal"})

	def test_an_erf_outside_the_plan_uses_its_opening_without_a_city(self):
		applicant = frappe._dict(recruitment_plan="PLAN-1", interview_city="Jhapa", interview_country="Nepal")
		opening, filters = self.find_opening(applicant, [None, "OPN-NORMAL"])

		self.assertEqual(opening, "OPN-NORMAL")
		self.assertEqual(filters, {"one_fm_erf": "ERF-2", "interview_city": ["is", "not set"]})

	def test_applicant_is_never_moved_to_another_city(self):
		applicant = frappe._dict(recruitment_plan="PLAN-1", interview_city="Jhapa", interview_country="Nepal")

		self.assertIsNone(self.find_opening(applicant, [None, None])[0])

	def test_applicant_without_a_city_prefers_an_opening_without_one(self):
		opening, filters = self.find_opening(frappe._dict(), ["OPN-NORMAL"])

		self.assertEqual(opening, "OPN-NORMAL")
		self.assertEqual(filters["interview_city"], ["is", "not set"])

	def test_sites_without_the_city_fields_work_as_before(self):
		self.assertEqual(self.find_opening(frappe._dict(), ["OPN"], has_field=False), ("OPN", {"one_fm_erf": "ERF-2"}))

	def test_the_city_check_needs_write_permission_on_the_applicant(self):
		from one_fm.overrides.job_applicant import get_city_left_by_erf_change

		applicant = MagicMock()
		applicant.check_permission.side_effect = frappe.PermissionError
		with (
			patch("one_fm.overrides.job_applicant.frappe.get_doc", return_value=applicant),
			self.assertRaises(frappe.PermissionError),
		):
			get_city_left_by_erf_change("HR-APP-TEST", "ERF-2")
