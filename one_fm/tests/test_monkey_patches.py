import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe import _dict
from frappe.automation.doctype.assignment_rule.assignment_rule import AssignmentRule
from frappe.tests.utils import FrappeTestCase
from erpnext.stock.doctype.item_price.item_price import ItemPrice

import frappe.core.doctype.user_permission.user_permission as user_permission
import frappe.workflow.doctype.workflow_action.workflow_action as workflow_action
from one_fm import hooks, monkey_patches
from one_fm.overrides.assignment_rule import AssignmentRuleOverride
from one_fm.overrides.employee import EmployeeOverride
from one_fm.overrides.interview_feedback import InterviewFeedbackOverride
from one_fm.overrides.item_price import ItemPriceDuplicateItem, ItemPriceOverride
from one_fm.overrides.workflow import get_next_possible_transitions
from one_fm.permissions import get_custom_user_permissions
from one_fm.utils import on_session_creation


class ExtendedAssignmentRule(AssignmentRuleOverride, AssignmentRule):
	pass


class ExtendedItemPrice(ItemPriceOverride, ItemPrice):
	pass


class TestNoMonkeyPatchesInInit(FrappeTestCase):
	def test_init_only_sets_version(self):
		source = Path(hooks.__file__).with_name("__init__.py").read_text()
		statements = ast.parse(source).body
		self.assertEqual([ast.unparse(s) for s in statements], ["__version__ = '16.0.0'"])

	def test_hooks_register_the_replacements(self):
		self.assertIn("one_fm.monkey_patches.apply", hooks.before_request)
		self.assertIn("one_fm.monkey_patches.apply", hooks.before_job)
		self.assertIn("one_fm.utils.on_session_creation", hooks.on_session_creation)
		self.assertEqual(hooks.extend_doctype_class["Item Price"], ["one_fm.overrides.item_price.ItemPriceOverride"])
		self.assertEqual(
			hooks.extend_doctype_class["Assignment Rule"], ["one_fm.overrides.assignment_rule.AssignmentRuleOverride"]
		)
		self.assertEqual(
			hooks.override_whitelisted_methods["frappe.workflow.doctype.workflow_action.workflow_action.confirm_action"],
			"one_fm.overrides.workflow.confirm_action",
		)

	def test_apply_replaces_core_functions(self):
		from erpnext.accounts.doctype.payment_entry.payment_entry import PaymentEntry
		from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals

		monkey_patches.apply()
		self.assertIs(user_permission.get_user_permissions, get_custom_user_permissions)
		self.assertIs(workflow_action.get_next_possible_transitions, get_next_possible_transitions)
		self.assertIs(PaymentEntry.add_party_gl_entries, monkey_patches.add_party_gl_entries_)
		self.assertIs(calculate_taxes_and_totals.calculate_item_values, monkey_patches.calculate_item_values)
		self.assertIs(calculate_taxes_and_totals.calculate_margin, monkey_patches.calculate_margin)


class TestEmployeeOverride(FrappeTestCase):
	def employee(self, designation):
		return EmployeeOverride({"doctype": "Employee", "name": "HR-EMP-T1", "reports_to": "HR-EMP-T1", "designation": designation})

	def test_only_general_manager_may_report_to_himself(self):
		self.employee("General Manager").validate_reports_to()
		self.assertRaises(frappe.ValidationError, self.employee("Accountant").validate_reports_to)

	def test_self_report_skips_tree_update(self):
		with patch("frappe.utils.nestedset.update_nsm") as update_nsm:
			self.employee("General Manager").update_nsm_model()
			update_nsm.assert_not_called()

			employee = self.employee("Accountant")
			employee.reports_to = "HR-EMP-T2"
			employee.update_nsm_model()
			update_nsm.assert_called_once_with(employee)


class TestInterviewFeedbackOverride(FrappeTestCase):
	def test_guest_skips_interviewer_check(self):
		feedback = InterviewFeedbackOverride({"doctype": "Interview Feedback", "interviewer": "x@example.com", "interview": "INT-T1"})
		target = "hrms.hr.doctype.interview_feedback.interview_feedback.get_applicable_interviewers"
		with patch(target, return_value=[]):
			frappe.set_user("Guest")
			self.addCleanup(frappe.set_user, "Administrator")
			feedback.validate_interviewer()
			frappe.set_user("Administrator")
			self.assertRaises(frappe.ValidationError, feedback.validate_interviewer)


class TestAssignmentRuleOverride(FrappeTestCase):
	def test_get_user_keeps_core_rules(self):
		rule = ExtendedAssignmentRule({"doctype": "Assignment Rule", "rule": "Weighted Distribution"})
		with patch.object(AssignmentRule, "get_weighted_user", return_value="weighted@example.com"):
			self.assertEqual(rule.get_user({}), "weighted@example.com")

	def test_get_user_based_on_process_task(self):
		rule = ExtendedAssignmentRule({"doctype": "Assignment Rule", "rule": "Based on Process Task", "custom_routine_task": "PT-1"})
		with patch("frappe.db.get_value", return_value="task@example.com") as get_value:
			self.assertEqual(rule.get_user({}), "task@example.com")
			get_value.assert_called_once_with("Process Task", "PT-1", "employee_user")

	def test_guest_assignment_keeps_session_user(self):
		rule = ExtendedAssignmentRule({"doctype": "Assignment Rule", "name": "_T Rule", "rule": "Round Robin", "description": "Please act"})
		doc = {"doctype": "ToDo", "name": "_T-TODO"}
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		with (
			patch.object(ExtendedAssignmentRule, "get_user", return_value="Administrator"),
			patch.object(ExtendedAssignmentRule, "db_set"),
			patch("frappe.desk.form.assign_to._add") as add,
		):
			self.assertTrue(rule.do_assignment(doc))
		self.assertEqual(frappe.session.user, "Guest")
		self.assertTrue(add.call_args.kwargs["ignore_permissions"])

	def test_unknown_user_is_not_assigned(self):
		rule = ExtendedAssignmentRule({"doctype": "Assignment Rule", "name": "_T Rule", "rule": "Round Robin"})
		with patch.object(ExtendedAssignmentRule, "get_user", return_value="nobody@example.invalid"):
			self.assertFalse(rule.do_assignment({"doctype": "ToDo", "name": "_T-TODO"}))


class TestItemPriceOverride(FrappeTestCase):
	def item_price(self, **values):
		return ExtendedItemPrice({"doctype": "Item Price", "name": "_T-IP-NEW", "item_code": "_T-IP-ITEM", "price_list": "_T-IP-PL", **values})

	def test_service_item_skips_date_check(self):
		item_price = self.item_price(valid_from="2026-12-10", valid_upto="2026-12-01")
		with patch.object(ExtendedItemPrice, "is_service_item", return_value=True):
			item_price.validate_from_to_dates("valid_from", "valid_upto")
		with patch.object(ExtendedItemPrice, "is_service_item", return_value=False):
			self.assertRaises(frappe.ValidationError, item_price.validate_from_to_dates, "valid_from", "valid_upto")

	def test_batch_is_part_of_duplicate_key(self):
		frappe.db.bulk_insert(
			"Item Price",
			fields=["name", "item_code", "price_list", "batch_no", "price_list_rate"],
			values=[["_T-IP-OLD", "_T-IP-ITEM", "_T-IP-PL", "_T-BATCH-1", 10]],
		)
		with patch.object(ExtendedItemPrice, "is_service_item", return_value=False):
			self.item_price(batch_no="_T-BATCH-2").check_duplicates()
			self.assertRaises(ItemPriceDuplicateItem, self.item_price(batch_no="_T-BATCH-1").check_duplicates)


class TestKeptPatches(FrappeTestCase):
	def test_extended_employee_permissions_carry_hide_descendants(self):
		core = {"Employee": [_dict(doc="HR-EMP-T1", applicable_for=None, is_default=0, hide_descendants=0)]}
		with (
			patch("one_fm.permissions.core_get_user_permissions", return_value=core),
			patch("one_fm.permissions.extend_user_permission", return_value=["HR-EMP-T1", "HR-EMP-T2"]),
			patch("frappe.db.get_single_value", return_value=1),
		):
			out = get_custom_user_permissions("x@example.com")
		self.assertEqual([d.doc for d in out["Employee"]], ["HR-EMP-T1", "HR-EMP-T2"])
		self.assertEqual(out["Employee"][1].hide_descendants, 0)

	def test_transitions_to_optional_states_are_skipped(self):
		transitions = [_dict(action="Approve", next_state="Approved"), _dict(action="Note", next_state="Noted")]
		doc = frappe.new_doc("ToDo")
		with (
			patch("frappe.get_all", return_value=transitions),
			patch("one_fm.overrides.workflow.get_state_optional_field_value", side_effect=lambda workflow, state: state == "Noted"),
			patch("one_fm.overrides.workflow.is_transition_condition_satisfied", return_value=True),
		):
			result = get_next_possible_transitions("_T Workflow", "Open", doc)
		self.assertEqual([t.action for t in result], ["Approve"])


class TestOnSessionCreation(FrappeTestCase):
	def test_guest_session_does_nothing(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		with patch("frappe.get_doc") as get_doc, patch("frappe.db.get_value") as get_value:
			on_session_creation()
		get_doc.assert_not_called()
		get_value.assert_not_called()

	def test_user_session_caches_employee(self):
		frappe.set_user("Administrator")
		frappe.session.user = "_t_session@example.com"
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.cache.delete_value("_t_session@example.com")
		with patch("frappe.db.get_value", return_value="HR-EMP-T1"):
			on_session_creation()
		self.assertEqual(frappe.cache.get_value("_t_session@example.com"), {"employee": "HR-EMP-T1"})

	def test_administrator_login_is_logged_and_ip_lookup_queued(self):
		frappe.set_user("Administrator")
		frappe.session.data = _dict(session_ip="127.0.0.1", last_updated=None, session_expiry=None, device="desktop", session_country=None)
		frappe.local.request = SimpleNamespace(environ={"HTTP_USER_AGENT": "test"})
		self.addCleanup(setattr, frappe.local, "request", None)
		with patch("frappe.get_doc") as get_doc, patch("frappe.enqueue") as enqueue:
			get_doc.return_value.insert.return_value.name = "LOG-1"
			on_session_creation()
		self.assertEqual(get_doc.call_args.args[0]["user_agent"], "test")
		self.assertNotIn("ip_detail", get_doc.call_args.args[0])
		self.assertEqual(enqueue.call_args.kwargs["log_name"], "LOG-1")
