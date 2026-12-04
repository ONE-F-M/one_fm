# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Bank Account Lifecycle process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

SCRIPTS = {
	"Sync Bank Account State": """# Runs after every state step, so it is safe to rerun on Retry.
# 1. Active Account clears Disabled and Inactive Account sets it (the old Workflow state update_field).
# 2. Copies the state onto the linked Onboard Employee while that onboarding is still at the
#    bank account stage (was one_fm.utils.update_onboarding_doc_for_bank_account, run on every on_update).
#    Moving the Onboard Employee itself to its "Bank Account" state is left to the Onboard Employee map.
doc.reload()

DISABLED = {"Active Account": 0, "Inactive Account": 1}
if doc.workflow_state in DISABLED and (doc.disabled or 0) != DISABLED[doc.workflow_state]:
	frappe.db.set_value("Bank Account", doc.name, "disabled", DISABLED[doc.workflow_state])

PAST_BANK_ACCOUNT_STAGE = ("Mobile App Enrolment", "Completed", "Cancelled")
PROGRESS = {
	"Draft": 0,
	"Open Request": 30,
	"Processing Bank Account Opening": 70,
	"Rejected by Accounts": 100,
	"Active Account": 100,
	"Inactive Account": 100,
}

if doc.onboard_employee:
	onboarding = frappe.db.get_value(
		"Onboard Employee",
		doc.onboard_employee,
		["workflow_state", "bank_account", "bank_account_progress", "bank_account_docstatus",
		 "bank_account_status", "account_name", "bank"],
		as_dict=True,
	)
	if onboarding and onboarding.workflow_state not in PAST_BANK_ACCOUNT_STAGE:
		new_values = {
			"bank_account": doc.name,
			"bank_account_progress": PROGRESS.get(doc.workflow_state, onboarding.bank_account_progress),
			"bank_account_docstatus": 2 if doc.workflow_state == "Rejected by Accounts" else 1,
			"bank_account_status": doc.workflow_state,
			"account_name": doc.account_name,
			"bank": doc.bank,
		}
		if any(str(onboarding.get(field) or "") != str(value or "") for field, value in new_values.items()):
			frappe.db.set_value("Onboard Employee", doc.onboard_employee, new_values)
""",
	"Assign Bank Account Step": """# Picks the assignee of the next Bank Account task from the state.
# - Draft, new account: the user of the active Process Task "Assigning Bank Account Creation Task"
#   (was the Assignment Rule "Action Draft - HR User", Based on Process Task).
# - Draft (existing account), Open Request, Processing: the Payroll Officer in
#   HR and Payroll Additional Settings (was one_fm.utils.notify_payroll_officer).
# - Active and Inactive: every Payroll Operator, with no ToDo, because the account waits there for good.
doc.reload()
result["assigned_user"] = ""
result["assigned_role"] = ""
state = doc.workflow_state

if state == "Draft" and doc.new_account:
	user = frappe.db.get_value(
		"Process Task",
		{"erp_document": "Bank Account", "task": "Assigning Bank Account Creation Task", "is_active": 1},
		"employee_user",
	)
	if user:
		result["assigned_user"] = user
	else:
		result["assigned_role"] = "Onboarding Officer"
elif state in ("Draft", "Open Request", "Processing Bank Account Opening"):
	officer = frappe.db.get_single_value("HR and Payroll Additional Settings", "payroll_officer")
	if officer:
		result["assigned_user"] = officer
	else:
		frappe.log_error(
			title="Bank Account: no Payroll Officer",
			message="Set the Payroll Officer in HR and Payroll Additional Settings. {0} was opened to every Payroll Operator.".format(doc.name),
		)
		result["assigned_role"] = "Payroll Operator"
else:
	result["assigned_role"] = "Payroll Operator"
""",
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	exec(
		SCRIPTS[script_name],
		{
			"frappe": frappe,
			"doc": doc,
			"task_data": task_data,
			"result": result,
			"context_doctype": "Bank Account",
			"context_docname": doc.name,
			"bpmn_id": "test",
		},
	)
	return result


def account(**values):
	doc = frappe._dict(
		name="BA-TEST",
		workflow_state="Draft",
		disabled=0,
		new_account=0,
		onboard_employee=None,
		account_name="Test Account",
		bank="Test Bank",
	)
	doc.update(values)
	doc.reload = lambda: None
	return doc


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestSyncBankAccountState(FrappeTestCase):
	def sync(self, doc, onboarding=None):
		with patch("frappe.db.set_value") as set_value, patch("frappe.db.get_value", return_value=onboarding):
			run("Sync Bank Account State", doc)
		return set_value.call_args_list

	def test_active_clears_disabled(self):
		calls = self.sync(account(workflow_state="Active Account", disabled=1))
		self.assertEqual(calls[0].args, ("Bank Account", "BA-TEST", "disabled", 0))

	def test_inactive_sets_disabled(self):
		calls = self.sync(account(workflow_state="Inactive Account", disabled=0))
		self.assertEqual(calls[0].args, ("Bank Account", "BA-TEST", "disabled", 1))

	def test_no_write_when_disabled_already_matches(self):
		self.assertEqual(self.sync(account(workflow_state="Active Account", disabled=0)), [])

	def test_onboarding_fields_written(self):
		onboarding = frappe._dict(workflow_state="Duty Commencement", bank_account_progress=0)
		calls = self.sync(account(workflow_state="Open Request", onboard_employee="OE-1"), onboarding)
		doctype, name, values = calls[0].args
		self.assertEqual((doctype, name), ("Onboard Employee", "OE-1"))
		self.assertEqual(values["bank_account_progress"], 30)
		self.assertEqual(values["bank_account_status"], "Open Request")
		self.assertEqual(values["bank_account_docstatus"], 1)

	def test_rejected_gives_docstatus_2(self):
		onboarding = frappe._dict(workflow_state="Duty Commencement")
		calls = self.sync(account(workflow_state="Rejected by Accounts", onboard_employee="OE-1"), onboarding)
		self.assertEqual(calls[0].args[2]["bank_account_docstatus"], 2)

	def test_onboarding_past_bank_stage_is_skipped(self):
		for state in ("Mobile App Enrolment", "Completed", "Cancelled"):
			onboarding = frappe._dict(workflow_state=state)
			self.assertEqual(self.sync(account(workflow_state="Open Request", onboard_employee="OE-1"), onboarding), [])


class TestAssignBankAccountStep(FrappeTestCase):
	def assign(self, doc, process_task_user=None, payroll_officer=None):
		with patch("frappe.db.get_value", return_value=process_task_user), patch(
			"frappe.db.get_single_value", return_value=payroll_officer
		), patch("frappe.log_error") as log_error:
			result = run("Assign Bank Account Step", doc)
		return result, log_error

	def test_new_draft_goes_to_process_task_user(self):
		result, _ = self.assign(account(new_account=1), process_task_user="hr@example.com")
		self.assertEqual((result["assigned_user"], result["assigned_role"]), ("hr@example.com", ""))

	def test_new_draft_without_process_task_goes_to_onboarding_officer_role(self):
		result, _ = self.assign(account(new_account=1))
		self.assertEqual((result["assigned_user"], result["assigned_role"]), ("", "Onboarding Officer"))

	def test_payroll_steps_go_to_payroll_officer(self):
		for doc in (
			account(new_account=0),
			account(workflow_state="Open Request", new_account=1),
			account(workflow_state="Processing Bank Account Opening", new_account=1),
		):
			result, _ = self.assign(doc, payroll_officer="payroll@example.com")
			self.assertEqual((result["assigned_user"], result["assigned_role"]), ("payroll@example.com", ""))

	def test_no_payroll_officer_falls_back_to_role_and_logs(self):
		result, log_error = self.assign(account(workflow_state="Open Request"))
		self.assertEqual((result["assigned_user"], result["assigned_role"]), ("", "Payroll Operator"))
		log_error.assert_called_once()

	def test_active_and_inactive_are_role_only(self):
		for state in ("Active Account", "Inactive Account"):
			result, _ = self.assign(account(workflow_state=state), payroll_officer="payroll@example.com")
			self.assertEqual((result["assigned_user"], result["assigned_role"]), ("", "Payroll Operator"))
