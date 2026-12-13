"""
Python side of the Quality Feedback Lifecycle move to Processa.

The Server Script bodies are mirrored in test_quality_feedback_processa_scripts.py. These tests
cover what the repo code does around the scripts, with processa_rules.site_rules patched.
"""
import os
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides import quality_feedback as controller
from one_fm.overrides.quality_feedback import QualityFeedbackOverride
from one_fm.templates.pages import quality_feedback as page
from one_fm.uniform_management.doctype.employee_uniform import employee_uniform

SITE_RULES = "one_fm.one_fm.processa_rules.site_rules"


class TestQualityFeedbackController(FrappeTestCase):
	def _feedback(self, current_score=0):
		doc = QualityFeedbackOverride.__new__(QualityFeedbackOverride)
		doc.custom_quality_score_percentage = current_score
		return doc

	def test_removed_python_is_gone(self):
		for name in (
			"calculate_quality_score_percentage",
			"send_quality_feedback_magic_link_to_employee",
			"send_quality_feedback_reminders",
		):
			self.assertFalse(hasattr(controller, name), name)
			self.assertFalse(hasattr(QualityFeedbackOverride, name), name)

	def test_on_update_throws_when_calculate_score_script_is_missing(self):
		with patch(SITE_RULES, return_value=None):
			with self.assertRaises(frappe.ValidationError) as ctx:
				self._feedback().on_update()
		self.assertIn("Server Script Quality Feedback - Calculate Score is missing", str(ctx.exception))

	def test_on_update_sets_score_from_the_script(self):
		doc = self._feedback(current_score=10)
		with patch(SITE_RULES, return_value={"quality_score": lambda d: 75.5}) as rules, patch.object(
			QualityFeedbackOverride, "db_set"
		) as db_set:
			doc.on_update()
		rules.assert_called_once_with("Quality Feedback - Calculate Score")
		db_set.assert_called_once_with("custom_quality_score_percentage", 75.5)

	def test_on_update_leaves_a_score_within_tolerance(self):
		doc = self._feedback(current_score=75.5)
		with patch(SITE_RULES, return_value={"quality_score": lambda d: 75.505}), patch.object(
			QualityFeedbackOverride, "db_set"
		) as db_set:
			doc.on_update()
		db_set.assert_not_called()

	def test_magic_link_url_needs_write_permission(self):
		with patch.object(controller.frappe, "has_permission", side_effect=frappe.PermissionError) as perm, patch.object(
			controller, "create_magic_link"
		) as create:
			with self.assertRaises(frappe.PermissionError):
				controller.get_quality_feedback_magic_link_url("QA-FEED-0001")
		perm.assert_called_once_with("Quality Feedback", "write", "QA-FEED-0001", throw=True)
		create.assert_not_called()


def link_row(docname, doctype="Quality Feedback"):
	return frappe._dict(reference_doctype=doctype, reference_docname=docname, link_for=doctype)


class TestQualityFeedbackPage(FrappeTestCase):
	def test_removed_page_code_is_gone(self):
		for name in ("rename_damage_attachment", "translate_text", "apply_workflow_ignore_permissions", "expire_magic_link"):
			self.assertFalse(hasattr(page, name), name)

	def test_link_for_another_document_is_refused(self):
		with patch.object(page, "authenticate_magic_link", return_value="ML-1"), patch.object(
			page.frappe.db, "get_value", return_value=link_row("QA-FEED-0002")
		):
			with self.assertRaises(frappe.PermissionError):
				page.check_magic_link("encrypted", "QA-FEED-0001")

	def test_link_for_this_document_is_accepted(self):
		with patch.object(page, "authenticate_magic_link", return_value="ML-1") as auth, patch.object(
			page.frappe.db, "get_value", return_value=link_row("QA-FEED-0001")
		):
			page.check_magic_link("encrypted", "QA-FEED-0001")
		auth.assert_called_once_with("encrypted", "Quality Feedback", "Quality Feedback")

	def test_link_of_another_doctype_with_the_same_name_is_refused(self):
		with patch.object(page, "authenticate_magic_link", return_value="ML-1"), patch.object(
			page.frappe.db, "get_value", return_value=link_row("QA-FEED-0001", "Job Applicant")
		):
			with self.assertRaises(frappe.PermissionError):
				page.check_magic_link("encrypted", "QA-FEED-0001")

	def test_missing_link_is_refused(self):
		with self.assertRaises(frappe.PermissionError):
			page.check_magic_link(None, "QA-FEED-0001")

	def test_guest_endpoints_refuse_a_link_for_another_document(self):
		with patch.object(page, "authenticate_magic_link", return_value="ML-1"), patch.object(
			page.frappe.db, "get_value", return_value=link_row("QA-FEED-0002")
		), patch.object(page.frappe, "get_doc") as get_doc:
			with self.assertRaises(frappe.PermissionError):
				page.get_feedback_data("QA-FEED-0001", "encrypted")
			with self.assertRaises(frappe.PermissionError):
				page.submit_feedback("QA-FEED-0001", "encrypted", ratings="[]")
		get_doc.assert_not_called()

	def test_get_context_puts_the_link_in_context(self):
		context = frappe._dict()
		with patch.object(page.frappe, "form_dict", frappe._dict(magic_link="encrypted")), patch.object(
			page, "authenticate_magic_link", return_value="ML-1"
		), patch.object(page.frappe.db, "get_value", return_value="QA-FEED-0001"):
			page.get_context(context)
		self.assertEqual(context.magic_link, "encrypted")
		self.assertEqual(context.docname, "QA-FEED-0001")


class TestEmployeeUniformQualityFeedbackWrapper(FrappeTestCase):
	def test_throws_when_create_schedule_script_is_missing(self):
		uniform = MagicMock()
		with patch.object(employee_uniform.frappe, "get_doc", return_value=uniform), patch(SITE_RULES, return_value=None):
			with self.assertRaises(frappe.ValidationError) as ctx:
				employee_uniform.create_quality_feedbacks("EUI-2026-00001", "[]")
		self.assertIn("Server Script Quality Feedback - Create Schedule is missing", str(ctx.exception))
		uniform.check_permission.assert_called_once_with("write")

	def test_calls_the_script_function(self):
		create = MagicMock(return_value="done")
		with patch.object(employee_uniform.frappe, "get_doc", return_value=MagicMock()), patch(
			SITE_RULES, return_value={"create_quality_feedbacks": create}
		) as rules:
			result = employee_uniform.create_quality_feedbacks("EUI-2026-00001", "[]")
		rules.assert_called_once_with("Quality Feedback - Create Schedule")
		create.assert_called_once_with("EUI-2026-00001", "[]")
		self.assertEqual(result, "done")

	def test_no_permission_stops_before_the_script(self):
		uniform = MagicMock()
		uniform.check_permission.side_effect = frappe.PermissionError
		with patch.object(employee_uniform.frappe, "get_doc", return_value=uniform), patch(SITE_RULES) as rules:
			with self.assertRaises(frappe.PermissionError):
				employee_uniform.create_quality_feedbacks("EUI-2026-00001", "[]")
		rules.assert_not_called()


class TestGuestEndpointsWithRealLinks(FrappeTestCase):
	"""submit_feedback and get_feedback_data against real Magic Link records."""

	def link(self, docname, expired=0, doctype="Quality Feedback"):
		from one_fm.one_fm.doctype.magic_link.magic_link import get_encrypted_magic_link

		magic_link = frappe.get_doc({
			"doctype": "Magic Link",
			"name": "ML-QF-TEST-" + frappe.generate_hash(length=8),
			"reference_doctype": doctype,
			"reference_docname": docname,
			"link_for": doctype,
			"expired": expired,
		})
		magic_link.db_insert()
		return get_encrypted_magic_link(magic_link.name)

	def assert_refused(self, docname, magic_link):
		with patch.object(page.frappe, "get_doc") as get_doc, patch("frappe.log_error"):
			with self.assertRaises(frappe.PermissionError):
				page.get_feedback_data(docname, magic_link)
			with self.assertRaises(frappe.PermissionError):
				page.submit_feedback(docname, magic_link, ratings="[]")
		get_doc.assert_not_called()

	def test_the_right_live_link_passes(self):
		page.check_magic_link(self.link("QA-FB-TEST-1"), "QA-FB-TEST-1")

	def test_a_link_for_another_feedback_is_refused(self):
		self.assert_refused("QA-FB-TEST-1", self.link("QA-FB-TEST-2"))

	def test_an_expired_link_is_refused(self):
		self.assert_refused("QA-FB-TEST-1", self.link("QA-FB-TEST-1", expired=1))

	def test_a_link_made_for_another_doctype_is_refused(self):
		self.assert_refused("QA-FB-TEST-1", self.link("QA-FB-TEST-1", doctype="Job Applicant"))

	def test_a_forged_or_missing_link_is_refused(self):
		self.assert_refused("QA-FB-TEST-1", "not-a-token")
		self.assert_refused("QA-FB-TEST-1", "")


class TestQualityFeedbackRetiredFiles(FrappeTestCase):
	def test_workflow_file_is_gone(self):
		self.assertFalse(os.path.exists(frappe.get_app_path("one_fm", "custom", "workflow", "quality_feedback.json")))

	def test_move_patch_is_registered_after_model_sync(self):
		path = frappe.get_app_path("one_fm", "patches.txt")
		with open(path) as f:
			text = f.read()
		self.assertGreater(
			text.index("move_quality_feedback_lifecycle_to_processa"), text.index("[post_model_sync]")
		)
