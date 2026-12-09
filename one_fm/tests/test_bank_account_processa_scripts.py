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
