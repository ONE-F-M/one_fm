# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt
"""WI-005132: the Payroll Entry and Salary Slip Python that stays after the rules moved to the map.

Mock-based: the map's Server Scripts are not in this repository, so the scripts are stood in for
by patching one_fm.one_fm.processa_rules.site_rules. The script behaviour itself (bank checks,
Missing Payroll Information, 90% rule) is not covered here.
"""

import frappe
from unittest.mock import patch

from frappe.tests.utils import FrappeTestCase

from one_fm.overrides import payroll_entry, salary_slip

SITE_RULES = "one_fm.one_fm.processa_rules.site_rules"


def make_slip(net_pay=100):
	return frappe._dict(employee="HR-EMP-1", employee_name="Test Employee", net_pay=net_pay)


class TestSalarySlipBeforeSubmit(FrappeTestCase):
	def rules(self, below, notify_calls, check_present=True, notify_present=True):
		scripts = {}
		if check_present:
			scripts[salary_slip.CHECK_NET_PAY_SCRIPT] = {"below_threshold": lambda doc: below}
		if notify_present:
			scripts[salary_slip.NOTIFY_NET_PAY_SCRIPT] = {"notify_payroll": notify_calls.append}
		return patch(SITE_RULES, side_effect=lambda name: scripts.get(name))

	def test_below_the_threshold_notifies_and_throws(self):
		notified = []
		with self.rules(True, notified), self.assertRaises(frappe.ValidationError) as context:
			salary_slip.salary_slip_before_submit(make_slip(), "before_submit")

		self.assertEqual(len(notified), 1)
		self.assertIn("Total deduction amount exceeds the permissible limit", str(context.exception))

	def test_at_the_threshold_passes_without_notifying(self):
		notified = []
		with self.rules(False, notified):
			salary_slip.salary_slip_before_submit(make_slip(), "before_submit")

		self.assertEqual(notified, [])

	def test_a_missing_check_script_throws(self):
		with self.rules(False, [], check_present=False), self.assertRaises(frappe.ValidationError):
			salary_slip.salary_slip_before_submit(make_slip(), "before_submit")

	def test_a_missing_notify_script_throws(self):
		with self.rules(False, [], notify_present=False), self.assertRaises(frappe.ValidationError):
			salary_slip.salary_slip_before_submit(make_slip(), "before_submit")

	def test_the_python_copies_of_the_rule_are_gone(self):
		for name in ("get_basic_salary", "notify_payroll"):
			self.assertFalse(hasattr(salary_slip, name), name)


class TestPayrollEntrySetBankDetails(FrappeTestCase):
	def run_set_bank_details(self, salary_mode, bank_account):
		rows = [frappe._dict(employee="HR-EMP-1")]

		def get_value(doctype, filters, fieldname=None, *args, **kwargs):
			if doctype == "Bank Account":
				return bank_account
			if doctype == "Employee":
				return salary_mode
			return "BK01"

		with patch("frappe.db.get_value", side_effect=get_value), patch("frappe.db.commit") as commit:
			result = payroll_entry.set_bank_details(frappe._dict(name="HR-PRUN-1"), rows)
		return rows, result, commit

	def test_it_sets_the_row_and_never_throws_on_bank_issues(self):
		for salary_mode, bank_account in (
			(None, None),
			("Bank", None),
			("Bank", ("", "Bank A", None)),
			("Cash", None),
		):
			rows, result, commit = self.run_set_bank_details(salary_mode, bank_account)
			self.assertIs(result, rows)
			self.assertEqual(rows[0].salary_mode, salary_mode)
			commit.assert_not_called()

	def test_it_sets_the_iban_and_bank_code(self):
		rows, _result, _commit = self.run_set_bank_details("Bank", ("KW00IBAN", "Bank A", "123"))

		self.assertEqual(rows[0].iban_number, "KW00IBAN")
		self.assertEqual(rows[0].bank_code, "BK01")


class TestOnHoldEmployees(FrappeTestCase):
	def test_it_is_not_whitelisted(self):
		self.assertNotIn(payroll_entry.on_hold_employees, frappe.whitelisted)

	def test_the_old_function_is_gone(self):
		self.assertFalse(hasattr(payroll_entry, "set_on_hold_employees"))

	def test_no_salary_structure_means_no_employees(self):
		entry = frappe._dict(make_filters=lambda: frappe._dict(
			company="C", currency="KWD", salary_slip_based_on_timesheet=0, payroll_frequency="Monthly"
		))
		with patch.object(payroll_entry, "get_salary_structure", return_value=[]):
			self.assertEqual(payroll_entry.on_hold_employees(entry), [])
