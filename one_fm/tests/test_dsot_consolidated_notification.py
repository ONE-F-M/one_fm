# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""DSOT approval email helpers: date cycles, links, the shared grid and the email actions.

The emails themselves are sent by the Employee Schedule Approval and DSOT Digest map
scripts (test_roster_processa_scripts); these helpers stay in Python because the scripts
import them.
"""

import inspect
import json
from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.operations.doctype.employee_schedule import dsot_notification
from one_fm.operations.doctype.employee_schedule.dsot_notification import (
	continuous_cycles,
	pending_list_url,
)

SEPT = "2026-09-%02d"


def sept(*days):
	return [SEPT % d for d in days]


def spans(cycles):
	return [(str(a), str(b)) for a, b in cycles]


class TestTheStoryScenarios(FrappeTestCase):
	"""The five scenarios in the story's own notes, by their numbers."""

	def test_scenario_1_a_single_date_is_one_cycle(self):
		# AC1: one email, reflecting the single date.
		self.assertEqual(spans(continuous_cycles(sept(13))), [("2026-09-13", "2026-09-13")])

	def test_scenario_1b_a_night_shift_is_still_one_request(self):
		# "13 Sept - 14 Sept (+1 day due to night shift) - 1 Request". The roll-over lives
		# in end_datetime; the schedule's own `date` is the 13th, so it is one row and one
		# cycle rather than a two-day range.
		self.assertEqual(spans(continuous_cycles(sept(13))), [("2026-09-13", "2026-09-13")])

	def test_scenario_2_a_continuous_week_is_one_cycle(self):
		# AC2: eight rows, one email, and the span is the whole range.
		self.assertEqual(
			spans(continuous_cycles(sept(13, 14, 15, 16, 17, 18, 19, 20))),
			[("2026-09-13", "2026-09-20")],
		)

	def test_scenario_3_a_gap_starts_a_new_cycle(self):
		self.assertEqual(
			spans(continuous_cycles(sept(13, 14, 15, 16, 17, 18, 19, 20, 23, 24))),
			[("2026-09-13", "2026-09-20"), ("2026-09-23", "2026-09-24")],
		)

	def test_scenario_4_three_cycles_are_three_emails(self):
		# AC3: one distinct notification per continuous cycle.
		cycles = continuous_cycles(
			sept(13, 14, 15, 16, 17, 18, 19, 20, 23, 24) + ["2026-10-03", "2026-10-04"]
		)
		self.assertEqual(len(cycles), 3)
		self.assertEqual(
			spans(cycles),
			[("2026-09-13", "2026-09-20"), ("2026-09-23", "2026-09-24"),
			 ("2026-10-03", "2026-10-04")],
		)

class TestTheCycleBoundaries(FrappeTestCase):
	"""Where a run of days starts and stops."""

	def test_a_month_boundary_is_still_continuous(self):
		# 30 September and 1 October are consecutive days; only the month changes.
		self.assertEqual(
			spans(continuous_cycles(["2026-09-30", "2026-10-01"])),
			[("2026-09-30", "2026-10-01")],
		)

	def test_a_year_boundary_is_still_continuous(self):
		self.assertEqual(
			spans(continuous_cycles(["2026-12-31", "2027-01-01"])),
			[("2026-12-31", "2027-01-01")],
		)

	def test_two_rows_on_one_date_are_one_day(self):
		# A second overtime row on the same date does not extend the cycle.
		self.assertEqual(
			spans(continuous_cycles(sept(13, 13, 14))), [("2026-09-13", "2026-09-14")]
		)

	def test_dates_out_of_order_still_group(self):
		# The roster does not promise an order, and a sort here is cheaper than trusting it.
		self.assertEqual(
			spans(continuous_cycles(sept(24, 13, 23, 14))),
			[("2026-09-13", "2026-09-14"), ("2026-09-23", "2026-09-24")],
		)

	def test_a_single_day_gap_is_a_gap(self):
		self.assertEqual(
			spans(continuous_cycles(sept(13, 15))),
			[("2026-09-13", "2026-09-13"), ("2026-09-15", "2026-09-15")],
		)

	def test_nothing_in_nothing_out(self):
		self.assertEqual(continuous_cycles([]), [])
		self.assertEqual(continuous_cycles([None, ""]), [])


class TestTheApproversLink(FrappeTestCase):
	"""AC6: the email lands on the cycle, not on one schedule."""

	def setUp(self):
		self.url = pending_list_url("HR-EMP-04448", "2026-09-13", "2026-09-20")

	def test_it_opens_the_list_view_not_a_document(self):
		self.assertIn("/app/employee-schedule?", self.url)

	def test_it_carries_all_three_filters(self):
		self.assertIn("employee=HR-EMP-04448", self.url)
		self.assertIn("workflow_state=Pending%20DSOT%20Approval", self.url)
		# The range as a between, so the approver does not have to reconstruct it.
		self.assertIn("date=%5B%22between%22%2C%5B%222026-09-13%22%2C%222026-09-20%22%5D%5D",
					  self.url)

	def test_the_filter_json_is_compact(self):
		# frappe.as_json pretty-prints, which pads the query string with encoded newlines.
		self.assertNotIn("%0A", self.url)

	def test_a_single_day_cycle_still_uses_a_range(self):
		# Same shape either way, so the approver's landing page behaves identically.
		url = pending_list_url("HR-EMP-00574", "2026-09-15", "2026-09-15")
		self.assertIn("%222026-09-15%22%2C%222026-09-15%22", url)


class TestTheBodyReadsLikeAnAssignment(FrappeTestCase):
	"""AC5's body: the same table every other assignment email on this site arrives in."""

	def body(self, start_day=13, end_day=20, shifts=8):
		from frappe.utils import getdate

		sent = {}
		original = dsot_notification.sendemail
		dsot_notification.sendemail = lambda **kwargs: sent.update(kwargs)
		try:
			dsot_notification.send_cycle_email(
				approver="Administrator",
				employee="HR-EMP-00001",
				employee_name="Test Employee",
				start=getdate(SEPT % start_day),
				end=getdate(SEPT % end_day),
				shifts=[frappe._dict(name="ES-TEST")] * shifts,
			)
		finally:
			dsot_notification.sendemail = original
		return sent.get("content") or ""

	def test_it_is_the_same_table_the_other_assignment_emails_use(self):
		# The five rows of one_fm/templates/emails/notification_log.html, which is what
		# every Notification Log email on this site is rendered through.
		body = self.body()
		for label in ("Document Name", "Document Type", "Description", "Content", "Document Link"):
			self.assertIn(f"<th>{label}</th>", body)

	def test_the_cycle_is_what_the_approver_is_told_to_act_on(self):
		# The single-row assignment named one date; this one has to name the range and
		# its size, or the approver cannot tell what they are being asked to clear.
		body = self.body()
		self.assertIn("13-09-2026 to 20-09-2026 (Total: 8 Shifts)", body)
		self.assertIn("Test Employee", body)

	def test_the_link_opens_the_pending_cycle_not_one_schedule(self):
		# AC6: the approver has to act on the whole cycle, and Bulk Approve lives in the
		# List View.
		body = self.body()
		self.assertIn("/app/employee-schedule?", body)
		self.assertNotIn("/app/employee-schedule/ES-TEST", body)

	def test_a_one_day_request_does_not_read_as_a_range(self):
		body = self.body(start_day=13, end_day=13, shifts=1)
		self.assertIn("on 13-09-2026", body)
		self.assertNotIn("from 13-09-2026", body)
		self.assertNotIn("Total:", body)


def schedule_row(name, employee="HR-EMP-00001", date=None, **extra):
	return frappe._dict(
		name=name,
		employee=employee,
		employee_name=extra.pop("employee_name", "Test Employee"),
		date=date or frappe.utils.today(),
		shift=extra.pop("shift", "Test Shift"),
		shift_type=extra.pop("shift_type", "Day"),
		**extra,
	)


class TestTheSharedTemplate(FrappeTestCase):
	def render(self, rows=None):
		rows = rows if rows is not None else [schedule_row("ES-1")]
		return dsot_notification.render_approval_request(
			"approver@example.com", rows, "Intro", digest_cutoff="2026-09-13 00:05:00"
		)

	def test_the_header_has_both_bulk_buttons_and_the_columns(self):
		html = self.render()
		for text in (
			"Approve All", "Reject All", "Date", "Employee ID", "Employee Name",
			"Basic (Shift Name)", "DSOT (Shift Name)", "Action",
		):
			self.assertIn(text, html)

	def test_each_row_has_its_own_approve_and_reject_links(self):
		html = self.render([schedule_row("ES-1"), schedule_row("ES-2")])
		self.assertEqual(html.count(">Approve</a>"), 2)
		self.assertEqual(html.count(">Reject</a>"), 2)
		self.assertIn("confirm_email_action", html)
		self.assertIn("_signature=", html)

	def test_the_bulk_links_sign_a_cutoff_not_a_name_list(self):
		html = self.render([schedule_row("ES-1"), schedule_row("ES-2")])
		self.assertIn("digest_cutoff=", html)
		# The only names in the email are the per-row ones.
		self.assertNotIn("names=ES-1%2CES-2", html)

	def test_styles_are_inline(self):
		html = self.render()
		self.assertIn('style="', html)
		self.assertNotIn("<style", html)


class TestTheEmailActionEndpoints(FrappeTestCase):
	"""The buttons complete the row's DSOT Decision task; the approval map applies the decision."""

	def test_both_are_guest_get_endpoints(self):
		for function in (dsot_notification.apply_email_action, dsot_notification.confirm_email_action):
			self.assertIn(function, frappe.whitelisted)
			self.assertIn(function, frappe.guest_methods)

	def test_a_bad_signature_does_nothing(self):
		with mock.patch.object(dsot_notification, "verify_request", return_value=False), mock.patch(
			"processa.api.instances.complete_task"
		) as complete, mock.patch.object(frappe.db, "commit") as commit, mock.patch.object(
			dsot_notification, "respond_email_action_page"
		):
			dsot_notification.apply_email_action(action="Approve", user="Administrator", names="ES-1")
		complete.assert_not_called()
		commit.assert_not_called()

	def test_only_approve_or_reject_is_accepted(self):
		with mock.patch.object(dsot_notification, "verify_request", return_value=True), mock.patch(
			"processa.api.instances.complete_task"
		) as complete, mock.patch.object(dsot_notification, "respond_email_action_page"):
			dsot_notification.apply_email_action(action="Delete", user="Administrator", names="ES-1")
		complete.assert_not_called()

	def test_a_guest_acts_as_the_signed_user_and_is_restored(self):
		seen = []
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		with mock.patch.object(dsot_notification, "verify_request", return_value=True), mock.patch.object(
			dsot_notification, "waiting_dsot_task", return_value=frappe._dict(parent="I-1", task_id="T-1")
		), mock.patch(
			"processa.api.instances.complete_task", side_effect=lambda *a: seen.append(frappe.session.user)
		), mock.patch.object(frappe.db, "savepoint"), mock.patch.object(frappe.db, "commit"), mock.patch.object(
			dsot_notification, "respond_email_action_page"
		):
			dsot_notification.apply_email_action(action="Approve", user="approver@example.com", names="ES-1")
		self.assertEqual(seen, ["approver@example.com"])
		self.assertEqual(frappe.session.user, "Guest")

	def test_it_completes_waiting_tasks_commits_once_and_skips_the_rest(self):
		tasks = {"ES-1": frappe._dict(parent="I-1", task_id="T-1"), "ES-2": None}
		with mock.patch.object(dsot_notification, "verify_request", return_value=True), mock.patch.object(
			dsot_notification, "waiting_dsot_task", side_effect=tasks.get
		), mock.patch("processa.api.instances.complete_task") as complete, mock.patch.object(
			frappe.db, "savepoint"
		), mock.patch.object(frappe.db, "commit") as commit, mock.patch.object(
			dsot_notification, "respond_email_action_page"
		) as page:
			dsot_notification.apply_email_action(action="Approve", user="Administrator", names="ES-1,ES-2")
		complete.assert_called_once_with("I-1", "T-1", json.dumps({"action": "Approve"}))
		commit.assert_called_once()
		html = page.call_args.args[1]
		self.assertIn("Approved: 1", html)
		self.assertIn("Skipped: 1", html)

	def test_a_refused_task_is_rolled_back_logged_and_skipped(self):
		with mock.patch.object(dsot_notification, "verify_request", return_value=True), mock.patch.object(
			dsot_notification, "waiting_dsot_task", return_value=frappe._dict(parent="I-1", task_id="T-1")
		), mock.patch(
			"processa.api.instances.complete_task", side_effect=frappe.PermissionError("not yours")
		), mock.patch.object(frappe.db, "savepoint"), mock.patch.object(
			frappe.db, "rollback"
		) as rollback, mock.patch.object(frappe, "log_error") as log_error, mock.patch.object(
			frappe.db, "commit"
		), mock.patch.object(dsot_notification, "respond_email_action_page") as page:
			dsot_notification.apply_email_action(action="Reject", user="someone@example.com", names="ES-1")
		rollback.assert_called_once_with(save_point=dsot_notification.SAVEPOINT)
		log_error.assert_called_once()
		self.assertIn("Skipped: 1", page.call_args.args[1])

	def test_the_confirm_page_changes_nothing_and_links_to_the_signed_apply_url(self):
		row = frappe._dict(
			name="ES-1", employee="HR-EMP-00001", employee_name="Test Employee",
			date=frappe.utils.today(), workflow_state=dsot_notification.PENDING_DSOT,
		)
		with mock.patch.object(dsot_notification, "verify_request", return_value=True), mock.patch.object(
			frappe, "get_all", return_value=[row]
		), mock.patch.object(dsot_notification, "basic_shifts", return_value={}), mock.patch.object(
			frappe.db, "commit"
		) as commit, mock.patch(
			"processa.api.instances.complete_task"
		) as complete, mock.patch.object(dsot_notification, "respond_email_action_page") as page:
			dsot_notification.confirm_email_action(action="Approve", user="Administrator", names="ES-1")
		commit.assert_not_called()
		complete.assert_not_called()
		self.assertIn("apply_email_action", page.call_args.kwargs["primary_action"])
		self.assertEqual(page.call_args.kwargs["primary_label"], "Confirm")

	def test_bulk_selection_uses_the_cutoff_rule(self):
		source = inspect.getsource(dsot_notification.selected_schedules)
		self.assertIn("pending_overtime_rows(digest_cutoff)", source)
		self.assertIn("creation <= cutoff", inspect.getsource(dsot_notification.pending_overtime_rows))
