# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.project_manpower_request import project_manpower_request as pmr_module

# Behaviour that used to live in this controller (validation, ERF headcount, assignments,
# remaining quantity) now runs in the Processa map's Server Scripts on the site. Those scripts
# are site records, not repo code, so they are not tested here.
REMOVED_METHODS = (
	"autoname",
	"validate",
	"on_update",
	"on_submit",
	"on_trash",
	"before_update_after_submit",
	"on_update_after_submit",
	"update_erf_headcount",
	"revert_erf_headcount",
	"reassign_owner_on_change_request",
	"close_owner_assignment_on_submit",
	"get_pmr_owner",
	"assign_recruiter",
	"calculate_remaining_qty",
	"update_select_field_options",
)


class TestProjectManpowerRequest(FrappeTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_controller_has_no_logic_left(self):
		cls = pmr_module.ProjectManpowerRequest
		for name in REMOVED_METHODS:
			# Document itself defines on_update-style hooks only as absent attributes
			self.assertNotIn(name, vars(cls), f"{name} should no longer be on the controller")
		self.assertFalse(hasattr(pmr_module, "get_autocomplete_options"))
		self.assertFalse(hasattr(pmr_module, "set_edit_reason"))

	def test_doctype_names_itself_with_the_expression(self):
		meta = frappe.get_meta("Project Manpower Request")
		self.assertEqual(meta.autoname, "PR.#####.{project_request_code}")
		self.assertEqual(meta.naming_rule, "Expression (old style)")

	def test_workflow_file_is_inactive_but_kept(self):
		path = frappe.get_app_path("one_fm", "custom", "workflow", "project_manpower_request.json")
		with open(path) as f:
			workflow = json.load(f)
		self.assertEqual(workflow["is_active"], 0)
		self.assertTrue(workflow["states"])

	def test_retire_patch_is_idempotent_and_safe_without_instances(self):
		from one_fm.patches.v15_0.retire_project_manpower_request_workflow import execute

		execute()
		execute()
		if frappe.db.exists("Workflow", "Project Manpower Request"):
			self.assertEqual(frappe.db.get_value("Workflow", "Project Manpower Request", "is_active"), 0)

	def test_retire_patch_never_starts_a_process(self):
		import inspect

		from one_fm.patches.v15_0 import retire_project_manpower_request_workflow as patch

		source = inspect.getsource(patch)
		self.assertNotIn("start_process", source)


# A Resignation Withdrawal counts itself on the replacement PMR through two Withdrawal map
# scripts. Their bodies are mirrored from the reviewed export; test_site_scripts_match_this_file
# catches a site copy that has drifted.
ADD_PMR_FULFILLMENT = "Resignation Withdrawal — Add PMR Fulfillment"
SET_PMR_WITHDRAWN = "Resignation Withdrawal — Set PMR Withdrawn"
WITHDRAWAL_SCRIPTS = {
	ADD_PMR_FULFILLMENT: '''# After Set Approved, step C (was process_withdrawal_approval): count this withdrawal on the replacement PMR.
# Runs as the approver who completed the Project Manager step (only shift workers get a PMR, so the last
# approver is a Project Manager; every Project Manager on production holds a role with PMR write).
# pmr.save() recalculates remaining_qty and number_to_hire and updates the ERF headcount, as today.
# A Comment on the PMR marks the count, so a Retry never counts the same withdrawal twice.
pmr_name = task_data.get("pmr_name")
marker = "Resignation withdrawal {0} counted".format(doc.name)
pmr = frappe.get_doc("Project Manpower Request", pmr_name)

already = frappe.db.exists("Comment", {
	"reference_doctype": "Project Manpower Request",
	"reference_name": pmr_name,
	"comment_type": "Info",
	"content": marker,
})

if not already:
	row = next((r for r in pmr.get("fulfillment_actions") or [] if r.action_type == "Resignation Withdrawal"), None)
	if row:
		row.qty = (row.qty or 0) + 1
	else:
		pmr.append("fulfillment_actions", {"action_type": "Resignation Withdrawal", "qty": 1})
	pmr.save()
	pmr.add_comment("Info", marker)

withdrawal_qty = sum((r.qty or 0) for r in pmr.get("fulfillment_actions") or [] if r.action_type == "Resignation Withdrawal")
result["fully_withdrawn"] = (pmr.remaining_qty or 0) == 0 and withdrawal_qty >= (pmr.count or 0)
''',
	SET_PMR_WITHDRAWN: '''# After Set Approved, step C: every person on the PMR withdrew, so the PMR is Withdrawn.
# The PMR Workflow has no transition to Withdrawn, so the state is written directly, as before. Safe to rerun.
pmr_name = task_data.get("pmr_name")
values = {"workflow_state": "Withdrawn"}
if frappe.db.has_column("Project Manpower Request", "status"):
	values["status"] = "Withdrawn"
frappe.db.set_value("Project Manpower Request", pmr_name, values)
''',
}


class FakePmr(frappe._dict):
	def append(self, table, row):
		self.setdefault(table, []).append(frappe._dict(row))

	def save(self):
		self.saves = (self.saves or 0) + 1

	def add_comment(self, comment_type, content):
		self.setdefault("comments", []).append(content)


def run_withdrawal_script(name, doc_name="HR-ERW-1", pmr=None, counted=False):
	namespace = {
		"frappe": frappe,
		"doc": frappe._dict(name=doc_name),
		"task_data": {"pmr_name": "PR01290"},
		"result": {},
	}
	with patch.object(frappe, "get_doc", return_value=pmr), patch.object(frappe.db, "exists", return_value=counted):
		exec(WITHDRAWAL_SCRIPTS[name], namespace)
	return namespace["result"]


class TestResignationWithdrawalFulfillment(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in WITHDRAWAL_SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)

	def test_first_withdrawal_adds_the_row_saves_and_is_fully_withdrawn(self):
		pmr = FakePmr(count=1, remaining_qty=0, fulfillment_actions=[])
		result = run_withdrawal_script(ADD_PMR_FULFILLMENT, pmr=pmr)
		self.assertEqual([(r.action_type, r.qty) for r in pmr.fulfillment_actions], [("Resignation Withdrawal", 1)])
		self.assertEqual(pmr.saves, 1)
		self.assertEqual(pmr.comments, ["Resignation withdrawal HR-ERW-1 counted"])
		self.assertTrue(result["fully_withdrawn"])

	def test_a_later_withdrawal_adds_to_the_row_and_is_not_fully_withdrawn(self):
		row = frappe._dict(action_type="Resignation Withdrawal", qty=1)
		pmr = FakePmr(count=3, remaining_qty=1, fulfillment_actions=[row])
		result = run_withdrawal_script(ADD_PMR_FULFILLMENT, pmr=pmr)
		self.assertEqual(row.qty, 2)
		self.assertEqual(len(pmr.fulfillment_actions), 1)
		self.assertFalse(result["fully_withdrawn"])

	def test_a_retry_does_not_count_twice(self):
		row = frappe._dict(action_type="Resignation Withdrawal", qty=1)
		pmr = FakePmr(count=1, remaining_qty=0, fulfillment_actions=[row])
		result = run_withdrawal_script(ADD_PMR_FULFILLMENT, pmr=pmr, counted=True)
		self.assertEqual(row.qty, 1)
		self.assertIsNone(pmr.saves)
		self.assertTrue(result["fully_withdrawn"])

	def test_set_pmr_withdrawn_writes_the_state(self):
		with patch.object(frappe.db, "has_column", return_value=True), patch.object(frappe.db, "set_value") as set_value:
			run_withdrawal_script(SET_PMR_WITHDRAWN)
		set_value.assert_called_once_with(
			"Project Manpower Request", "PR01290", {"workflow_state": "Withdrawn", "status": "Withdrawn"}
		)
