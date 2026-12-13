# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt
"""The Server Scripts the Payroll Entry Lifecycle process runs, and the Python that stays.

The scripts live on the site and move between sites with the process export, so their bodies
are mirrored in SCRIPTS. test_site_scripts_match_this_file catches a site copy that has drifted
from the reviewed one. The Trigger Monthly Payroll Run scripts are in test_payroll_processa_scripts.py.
"""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides import payroll_entry, salary_slip

SCRIPTS = {
	"Payroll Entry Lifecycle - Assign Payroll Operator": r'''# Every task of this map goes to the Payroll Operator role (Payroll Entry write and submit on production).
result["assigned_user"] = ""
result["assigned_role"] = "Payroll Operator"
''',
	"Payroll Entry Lifecycle - Check Attendance": r'''# With Validate Attendance ticked, every employee must have attendance (or a holiday) for each day of the
# period, the same rule HRMS checks before the Payroll Entry can be submitted.
payroll_entry = frappe.get_doc(context_doctype, context_docname)
unmarked = payroll_entry.get_employees_with_unmarked_attendance() or []
result["unmarked_attendance"] = [row.get("employee") for row in unmarked]
result["attendance_up_to_date"] = not unmarked
''',
	"Payroll Entry Lifecycle - Check Employee Bank Details": r'''# Every employee row needs a Salary Mode. Salary Mode Bank also needs a Bank Account (party = the employee)
# with a bank and an account number. Employees left out of Get Employees for On Hold attendance in the period
# (same roster type as the Payroll Type) are reported too, but do not stop the payroll.
# This was the check inside Get Employees (set_bank_details and set_on_hold_employees).
from one_fm.overrides.payroll_entry import on_hold_employees

payroll_entry = frappe.get_doc(context_doctype, context_docname)
bank_issues = []
for row in payroll_entry.employees:
	salary_mode = frappe.db.get_value("Employee", row.employee, "salary_mode")
	bank = frappe.db.get_value("Bank Account", {"party": row.employee}, ["bank", "bank_account_no"], as_dict=True) or frappe._dict()
	issue = None
	if not salary_mode:
		issue = "No salary mode"
	elif salary_mode == "Bank" and not bank.bank:
		issue = "No bank account"
	elif salary_mode == "Bank" and not bank.bank_account_no:
		issue = "No account no."
	if issue:
		bank_issues.append({"employee": row.employee, "salary_mode": salary_mode or "", "issue": issue})

on_hold = [
	{"employee": employee, "salary_mode": "N/A", "issue": "On-Hold attendance records"}
	for employee in on_hold_employees(payroll_entry)
]

result["has_employees"] = bool(payroll_entry.employees)
result["bank_issues"] = bank_issues
result["missing_payroll_information_rows"] = bank_issues + on_hold
result["bank_details_ok"] = bool(payroll_entry.employees) and not bank_issues
''',
	"Payroll Entry Lifecycle - Check Net Pay Threshold": r'''# Kuwaiti law: after deductions, net pay must be at least 90% of the employee's basic salary
# (the Basic component of the Salary Structure on the latest submitted Salary Structure Assignment).
# Salary Slip before_submit runs below_threshold through processa_rules.site_rules, so this script holds the rule.
MINIMUM_SHARE = 0.9


def basic_salary(employee):
	structure = frappe.db.get_value(
		"Salary Structure Assignment", {"docstatus": 1, "employee": employee}, "salary_structure", order_by="from_date desc"
	)
	if not structure:
		frappe.throw(frappe._("No Assigned Salary Structure found for the selected employee."))
	return frappe.utils.flt(frappe.db.get_value(
		"Salary Detail", {"parenttype": "Salary Structure", "parent": structure, "salary_component": "Basic"}, "amount"
	))


def below_threshold(slip):
	return frappe.utils.flt(slip.net_pay) < MINIMUM_SHARE * basic_salary(slip.employee)


if bpmn_id:
	payroll_entry = frappe.get_doc(context_doctype, context_docname)
	slips_ready = (
		payroll_entry.docstatus == 1
		and payroll_entry.salary_slips_created
		and payroll_entry.status != "Queued"
	)
	below = []
	if slips_ready:
		slips = frappe.get_all(
			"Salary Slip",
			filters={"payroll_entry": payroll_entry.name, "docstatus": 0},
			fields=["name", "employee", "employee_name", "net_pay"],
		)
		for slip in slips:
			try:
				if below_threshold(slip):
					below.append({"salary_slip": slip.name, "employee": slip.employee, "employee_name": slip.employee_name})
			except frappe.ValidationError:
				below.append({"salary_slip": slip.name, "employee": slip.employee, "employee_name": slip.employee_name})
	result["slips_ready"] = bool(slips_ready)
	result["net_pay_below_threshold"] = below
	result["net_pay_ok"] = bool(slips_ready) and not below
''',
	"Payroll Entry Lifecycle - Create Missing Payroll Information": r'''# Writes the rows of the check before into the Missing Payroll Information record of this Payroll Entry
# (created once, then appended to, as Get Employees did). When bank details are missing, the list is also
# posted as a comment on the Payroll Entry, so the Payroll Operator sees it on the review task.
rows = task_data.get("missing_payroll_information_rows") or []
result["missing_payroll_information"] = ""

if rows:
	name = frappe.db.exists("Missing Payroll Information", {"payroll_entry": context_docname})
	if name:
		record = frappe.get_doc("Missing Payroll Information", name)
		for row in rows:
			record.append("missing_payroll_information_detail", row)
		record.save()
	else:
		record = frappe.get_doc({
			"doctype": "Missing Payroll Information",
			"payroll_entry": context_docname,
			"missing_payroll_information_detail": rows,
		}).insert()
	result["missing_payroll_information"] = record.name

	bank_issues = task_data.get("bank_issues") or []
	if bank_issues:
		message = frappe.render_template(
			"one_fm/api/doc_methods/templates/payroll/bank_issue.html",
			{"employees": [frappe._dict(r) for r in bank_issues], "mpi": record},
		)
		frappe.get_doc(context_doctype, context_docname).add_comment("Comment", message)

if not task_data.get("has_employees"):
	frappe.get_doc(context_doctype, context_docname).add_comment(
		"Comment", frappe._("No employees on this Payroll Entry. Use Get Employees, then complete the task.")
	)
''',
	"Payroll Entry Lifecycle - Create Salary Slips": r'''# Submitting the Payroll Entry makes the salary slips (HRMS on_submit; queued when over 30 employees).
# Safe to run again: a submitted entry whose slips are missing and not queued gets them made again.
# A refused submit (for example a salary slip already made for the period) is posted as a comment and
# the Payroll Operator fixes it on the next task.
payroll_entry = frappe.get_doc(context_doctype, context_docname)
result["salary_slip_error"] = ""
try:
	if payroll_entry.docstatus == 0:
		payroll_entry.submit()
	elif payroll_entry.docstatus == 1 and not payroll_entry.salary_slips_created and payroll_entry.status != "Queued":
		payroll_entry.create_salary_slips()
except frappe.ValidationError as e:
	result["salary_slip_error"] = str(e)
	payroll_entry.add_comment("Comment", frappe._("Salary slips were not made: {0}").format(str(e)))
''',
	"Payroll Entry Lifecycle - Make Bank Entry": r'''# Makes the draft bank Journal Entry for the submitted salary slips (HRMS make_bank_entry), once their
# submission has finished. bank_entry_status: Made, Nothing to Pay (slips total 0, HRMS makes no entry),
# Wait (submission still queued) or Failed.
# Safe to run again: a standing bank entry for this Payroll Entry is reused.
payroll_entry = frappe.get_doc(context_doctype, context_docname)
existing = frappe.get_all(
	"Journal Entry",
	filters=[
		["Journal Entry Account", "reference_type", "=", "Payroll Entry"],
		["Journal Entry Account", "reference_name", "=", payroll_entry.name],
		["voucher_type", "=", "Bank Entry"],
		["docstatus", "<", 2],
	],
	pluck="name",
	limit=1,
)
if existing:
	result["bank_entry"] = existing[0]
	result["bank_entry_status"] = "Made"
elif payroll_entry.status == "Queued":
	result["bank_entry_status"] = "Wait"
elif payroll_entry.salary_slips_submitted:
	bank_entry = payroll_entry.make_bank_entry()
	result["bank_entry"] = bank_entry.name if bank_entry else ""
	result["bank_entry_status"] = "Made" if bank_entry else "Nothing to Pay"
else:
	result["bank_entry_status"] = "Failed"
''',
	"Payroll Entry Lifecycle - Notify Net Pay Below Threshold": r'''# Tells the payroll notifications mailbox (HR Settings) about each salary slip whose deductions take net pay
# below the legal minimum. Salary Slip before_submit runs notify_payroll through processa_rules.site_rules.
from one_fm.api.notification import create_notification_log


def notify_payroll(slip):
	email = frappe.db.get_single_value("HR Settings", "payroll_notifications_email")
	message = frappe._("Total deduction amount exceeds the permissible limit in Salary Slip for {0}").format(
		"{0}:{1}".format(slip.employee, slip.employee_name)
	)
	create_notification_log(
		frappe._("Urgent Attention Needed: Issues with maximum deduction in Payroll"),
		message,
		[email],
		frappe.get_doc("Salary Slip", slip.name),
	)


if bpmn_id:
	for row in task_data.get("net_pay_below_threshold") or []:
		notify_payroll(frappe._dict(row, name=row["salary_slip"]))
''',
	"Payroll Entry Lifecycle - Submit Salary Slips": r'''# Submits the draft salary slips of this Payroll Entry (HRMS submit_salary_slips: queued when over 30;
# it books the accrual Journal Entry and emails the slips when Payroll Settings says so).
# Safe to run again: only draft slips are taken.
payroll_entry = frappe.get_doc(context_doctype, context_docname)
if frappe.db.exists("Salary Slip", {"payroll_entry": payroll_entry.name, "docstatus": 0}):
	payroll_entry.submit_salary_slips()
''',
}

PREFIX = "Payroll Entry Lifecycle - "
SITE_RULES = "one_fm.one_fm.processa_rules.site_rules"


def load(script_name, bpmn_id="test", **task_data):
	"""Run a script the way the Processa engine does; return its namespace and result."""
	result = {}
	namespace = {"frappe": frappe, "_": frappe._, "doc": frappe._dict(), "task_data": task_data, "result": result,
		"context_doctype": "Payroll Entry", "context_docname": "PE-1", "bpmn_id": bpmn_id}
	exec(SCRIPTS[script_name], namespace)
	return namespace, result


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestCheckEmployeeBankDetails(FrappeTestCase):
	def run_script(self, employees, on_hold=()):
		"""employees: {employee: (salary_mode, bank, bank_account_no) or (salary_mode, None)}"""
		entry = frappe._dict(employees=[frappe._dict(employee=e) for e in employees])

		def get_value(doctype, filters=None, fieldname=None, *args, **kwargs):
			if doctype == "Employee":
				return employees[filters][0]
			account = employees[filters["party"]][1:]
			return frappe._dict(bank=account[0], bank_account_no=account[1]) if account[0] else None

		with patch("one_fm.overrides.payroll_entry.on_hold_employees", return_value=list(on_hold)), \
				patch("frappe.get_doc", return_value=entry), patch("frappe.db.get_value", side_effect=get_value):
			_namespace, result = load(PREFIX + "Check Employee Bank Details")
		return result

	def test_each_missing_bank_detail_is_an_issue_and_cash_passes(self):
		result = self.run_script({
			"E1": (None, None, None),
			"E2": ("Bank", None, None),
			"E3": ("Bank", "NBK", None),
			"E4": ("Cash", None, None),
		})
		self.assertEqual([(i["employee"], i["issue"]) for i in result["bank_issues"]],
			[("E1", "No salary mode"), ("E2", "No bank account"), ("E3", "No account no.")])
		self.assertFalse(result["bank_details_ok"])

	def test_on_hold_employees_are_listed_but_do_not_stop_the_payroll(self):
		result = self.run_script({"E4": ("Cash", None, None), "E5": ("Bank", "NBK", "123")}, on_hold=["E9"])
		self.assertTrue(result["bank_details_ok"])
		self.assertEqual(result["bank_issues"], [])
		self.assertEqual(result["missing_payroll_information_rows"],
			[{"employee": "E9", "salary_mode": "N/A", "issue": "On-Hold attendance records"}])

	def test_no_employees_is_not_ok(self):
		result = self.run_script({})
		self.assertFalse(result["has_employees"])
		self.assertFalse(result["bank_details_ok"])


class TestCreateMissingPayrollInformation(FrappeTestCase):
	BANK_ROW = {"employee": "E1", "salary_mode": "", "issue": "No salary mode"}
	HOLD_ROW = {"employee": "E9", "salary_mode": "N/A", "issue": "On-Hold attendance records"}

	def run_script(self, existing, rows, bank_issues):
		record = MagicMock()
		record.name = "MPI-1"
		record.insert.return_value = record
		entry = MagicMock()
		created = []

		def get_doc(*args, **kwargs):
			if isinstance(args[0], dict):
				created.append(args[0])
				return record
			return record if args[0] == "Missing Payroll Information" else entry

		with patch("frappe.db.exists", return_value=existing), patch("frappe.get_doc", side_effect=get_doc), \
				patch("frappe.render_template", return_value="<table/>"):
			_namespace, result = load(PREFIX + "Create Missing Payroll Information",
				missing_payroll_information_rows=rows, bank_issues=bank_issues, has_employees=True)
		return record, entry, created, result

	def test_the_first_run_creates_the_record_and_posts_the_bank_issues(self):
		record, entry, created, result = self.run_script(None, [self.BANK_ROW, self.HOLD_ROW], [self.BANK_ROW])
		self.assertEqual(created[0]["missing_payroll_information_detail"], [self.BANK_ROW, self.HOLD_ROW])
		record.insert.assert_called_once_with()
		entry.add_comment.assert_called_once_with("Comment", "<table/>")
		self.assertEqual(result["missing_payroll_information"], "MPI-1")

	def test_the_next_run_appends_to_the_record(self):
		record, _entry, created, _result = self.run_script("MPI-1", [self.BANK_ROW], [self.BANK_ROW])
		self.assertEqual(created, [])
		record.append.assert_called_once_with("missing_payroll_information_detail", self.BANK_ROW)
		record.save.assert_called_once_with()

	def test_on_hold_rows_alone_post_no_comment(self):
		_record, entry, _created, _result = self.run_script(None, [self.HOLD_ROW], [])
		entry.add_comment.assert_not_called()


class TestCheckNetPayThreshold(FrappeTestCase):
	def get_value(self, doctype, filters=None, fieldname=None, *args, **kwargs):
		if doctype == "Salary Structure Assignment":
			return None if filters["employee"] == "E3" else "SS-1"
		if doctype == "Salary Detail":
			return 1000

	def run_map(self, entry, slips):
		with patch("frappe.get_doc", return_value=entry), patch("frappe.get_all", return_value=slips) as get_all, \
				patch("frappe.db.get_value", side_effect=self.get_value):
			_namespace, result = load(PREFIX + "Check Net Pay Threshold")
		return result, get_all

	def test_below_threshold_is_90_percent_of_basic(self):
		namespace, _result = load(PREFIX + "Check Net Pay Threshold", bpmn_id="")
		with patch("frappe.db.get_value", side_effect=self.get_value):
			self.assertTrue(namespace["below_threshold"](frappe._dict(employee="E1", net_pay=890)))
			self.assertFalse(namespace["below_threshold"](frappe._dict(employee="E1", net_pay=900)))

	def test_89_percent_and_no_salary_structure_are_listed(self):
		entry = frappe._dict(name="PE-1", docstatus=1, salary_slips_created=1, status="Submitted")
		slips = [frappe._dict(name="SS-89", employee="E1", employee_name="A", net_pay=890),
			frappe._dict(name="SS-90", employee="E2", employee_name="B", net_pay=900),
			frappe._dict(name="SS-NONE", employee="E3", employee_name="C", net_pay=5000)]
		result, _get_all = self.run_map(entry, slips)
		self.assertTrue(result["slips_ready"])
		self.assertEqual([r["salary_slip"] for r in result["net_pay_below_threshold"]], ["SS-89", "SS-NONE"])
		self.assertFalse(result["net_pay_ok"])

	def test_queued_slips_are_not_ready(self):
		entry = frappe._dict(name="PE-1", docstatus=1, salary_slips_created=1, status="Queued")
		result, get_all = self.run_map(entry, [])
		get_all.assert_not_called()
		self.assertFalse(result["slips_ready"])
		self.assertFalse(result["net_pay_ok"])


class TestNotifyNetPayBelowThreshold(FrappeTestCase):
	def test_each_listed_slip_is_notified_to_the_payroll_mailbox(self):
		rows = [{"salary_slip": "SS-1", "employee": "E1", "employee_name": "A"}]
		with patch("one_fm.api.notification.create_notification_log") as create_notification_log, \
				patch("frappe.db.get_single_value", return_value="payroll@example.com"), patch("frappe.get_doc"):
			load(PREFIX + "Notify Net Pay Below Threshold", net_pay_below_threshold=rows)
		create_notification_log.assert_called_once()
		self.assertEqual(create_notification_log.call_args.args[2], ["payroll@example.com"])
		self.assertIn("E1:A", create_notification_log.call_args.args[1])


class TestMakeBankEntry(FrappeTestCase):
	def run_script(self, bank_entry, existing=()):
		entry = frappe._dict(name="PE-1", status="Submitted", salary_slips_submitted=1, make_bank_entry=lambda: bank_entry)
		with patch("frappe.get_doc", return_value=entry), patch("frappe.get_all", return_value=list(existing)):
			return load(PREFIX + "Make Bank Entry")[1]

	def test_a_made_entry_is_reported(self):
		self.assertEqual(self.run_script(frappe._dict(name="JV-1")), {"bank_entry": "JV-1", "bank_entry_status": "Made"})

	def test_slips_totalling_zero_make_no_entry_and_do_not_crash(self):
		self.assertEqual(self.run_script(None), {"bank_entry": "", "bank_entry_status": "Nothing to Pay"})

	def test_a_standing_entry_is_reused(self):
		self.assertEqual(self.run_script(None, existing=["JV-0"]), {"bank_entry": "JV-0", "bank_entry_status": "Made"})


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

	def test_the_guard_runs_the_reviewed_rule(self):
		check, _result = load(PREFIX + "Check Net Pay Threshold", bpmn_id="")
		notified = []
		scripts = {salary_slip.CHECK_NET_PAY_SCRIPT: check,
			salary_slip.NOTIFY_NET_PAY_SCRIPT: {"notify_payroll": notified.append}}
		get_value = TestCheckNetPayThreshold.get_value
		with patch(SITE_RULES, side_effect=scripts.get), \
				patch("frappe.db.get_value", side_effect=lambda *a, **k: get_value(None, *a, **k)):
			salary_slip.salary_slip_before_submit(make_slip(net_pay=900), "before_submit")
			with self.assertRaises(frappe.ValidationError):
				salary_slip.salary_slip_before_submit(make_slip(net_pay=890), "before_submit")
		self.assertEqual(len(notified), 1)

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
