# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

from frappe.tests.utils import FrappeTestCase

from one_fm.api.v1 import employee_checkin_issue as api
from one_fm.operations.doctype.employee_checkin_issue import employee_checkin_issue as controller

REMOVED_FROM_CONTROLLER = (
	"create_checkin_issue",
	"response",
	"get_employee_user_id",
	"get_shift_details",
	"workflow_approve_reject",
	"send_workflow_action_email",
)
REMOVED_FROM_API = ("get_shift_details", "notify_for_employee_checkin_issue_status", "create_notification_log")
KEPT_IN_API = (
	"create_employee_checkin_issue",
	"list_employee_checkin_issue",
	"employee_checkin_issue_details",
	"get_issue_type",
	"get_checkin_issue_list",
)


class TestEmployeeCheckinIssueCleanup(FrappeTestCase):
	def test_controller_left_over_code_is_gone(self):
		for name in REMOVED_FROM_CONTROLLER:
			self.assertFalse(hasattr(controller, name), name)

	def test_api_left_over_code_is_gone(self):
		for name in REMOVED_FROM_API:
			self.assertFalse(hasattr(api, name), name)

	def test_used_code_is_kept(self):
		self.assertTrue(callable(controller.fetch_approver))
		self.assertTrue(callable(controller.get_approver))
		for name in KEPT_IN_API:
			self.assertTrue(callable(getattr(api, name)), name)
