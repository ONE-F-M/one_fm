# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Appraisal Lifecycle process runs, and the Python around them (WI-005266).

The scripts live on the site and move between sites with the process export, so their bodies
are mirrored here and test_site_scripts_match_this_file catches a site copy that has drifted.

SCRIPTS is EMPTY on purpose: the reviewed script bodies (corrected/WI-005266/scripts/) were not
in the repository when this was written, and they are not invented here. Paste each body in as
SCRIPTS["Appraisal - <name>"] = \"\"\"...\"\"\" for: Get Employee Project and Site, Identify Site
Supervisor, Fetch Attendance Data, Calculate Attendance Summary, Fetch Penalty Data, Populate
Penalty Fields and Calculate Goal Score. The script-behaviour tests (attendance summary, goal
score, penalties) must be added with them.
"""

import os
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.appraisal import get_appraisal_custom_fields
from one_fm.overrides.appraisal import AppraisalOverride

SITE_RULES = "one_fm.one_fm.processa_rules.site_rules"

SCRIPTS = {}


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class FakeKra:
	"""Stands in for an Appraisal KRA row."""

	def __init__(self, kra, per_weightage):
		self.kra = kra
		self.per_weightage = per_weightage
		self.goal_completion = 0
		self.goal_score = 0
		self.updated = False

	def precision(self, fieldname):
		return 3

	def db_update(self):
		self.updated = True


class TestAppraisalSetGoalScore(FrappeTestCase):
	def _appraisal(self, *kras):
		doc = AppraisalOverride.__new__(AppraisalOverride)
		doc.employee = "HR-EMP-TEST-1"
		doc.appraisal_cycle = "CYCLE-TEST-1"
		doc.appraisal_kra = list(kras)
		return doc

	def test_the_validate_override_and_avg_import_are_gone(self):
		from one_fm.overrides import appraisal as module

		self.assertNotIn("validate", AppraisalOverride.__dict__)
		self.assertFalse(hasattr(module, "Avg"))

	def test_throws_when_the_goal_score_script_is_missing(self):
		doc = self._appraisal(FakeKra("KRA-1", 50))
		with patch(SITE_RULES, return_value=None) as rules:
			with self.assertRaises(frappe.ValidationError) as ctx:
				doc.set_goal_score()
		rules.assert_called_once_with("Appraisal - Calculate Goal Score")
		self.assertIn("Server Script Appraisal - Calculate Goal Score is missing", str(ctx.exception))

	def test_gives_the_old_values_when_the_script_exists(self):
		first, second, empty = FakeKra("KRA-1", 40), FakeKra("KRA-2", 60), FakeKra("KRA-3", 10)
		averages = {"KRA-1": 80.0, "KRA-2": 50.0, "KRA-3": None}
		calls = []

		def kra_goal_completion(employee, kra, appraisal_cycle):
			calls.append((employee, kra, appraisal_cycle))
			return averages[kra]

		doc = self._appraisal(first, second, empty)
		with patch(SITE_RULES, return_value={"kra_goal_completion": kra_goal_completion}), patch.object(
			AppraisalOverride, "calculate_total_score"
		) as total, patch.object(AppraisalOverride, "calculate_final_score") as final, patch.object(
			AppraisalOverride, "db_update"
		) as db_update:
			result = doc.set_goal_score()

		self.assertIs(result, doc)
		self.assertEqual((first.goal_completion, first.goal_score), (80.0, 32.0))
		self.assertEqual((second.goal_completion, second.goal_score), (50.0, 30.0))
		# No goals with progress: SQL AVG gave NULL, which flt turned into 0.
		self.assertEqual((empty.goal_completion, empty.goal_score), (0, 0))
		self.assertEqual(calls, [("HR-EMP-TEST-1", k, "CYCLE-TEST-1") for k in ("KRA-1", "KRA-2", "KRA-3")])
		total.assert_called_once_with()
		final.assert_not_called()
		db_update.assert_not_called()
		self.assertFalse(first.updated)

	def test_update_saves_the_rows_and_the_final_score(self):
		kra = FakeKra("KRA-1", 100)
		doc = self._appraisal(kra)
		with patch(SITE_RULES, return_value={"kra_goal_completion": lambda *a: 70}), patch.object(
			AppraisalOverride, "calculate_total_score"
		), patch.object(AppraisalOverride, "calculate_final_score") as final, patch.object(
			AppraisalOverride, "db_update"
		) as db_update:
			doc.set_goal_score(update=True)

		self.assertTrue(kra.updated)
		self.assertEqual(kra.goal_score, 70)
		final.assert_called_once_with()
		db_update.assert_called_once_with()


class TestAppraisalFieldsAndPatch(FrappeTestCase):
	def test_custom_fields_are_read_only_and_ordered(self):
		fields = get_appraisal_custom_fields()["Appraisal"]
		by_name = {f["fieldname"]: f for f in fields}

		self.assertEqual(by_name["workflow_state"]["options"], "Workflow State")
		self.assertEqual(by_name["workflow_state"]["allow_on_submit"], 1)
		self.assertEqual(by_name["site_supervisor"]["options"], "Employee")
		self.assertEqual(by_name["site_supervisor_user"]["options"], "User")
		self.assertEqual(by_name["attendance_and_discipline_section"]["insert_after"], "final_score")
		self.assertEqual(by_name["attendance_and_discipline_section"]["label"], "Attendance and Discipline")
		self.assertEqual(
			{n: by_name[n]["fieldtype"] for n in by_name if n.endswith(("_days", "_hours", "_overtime", "_penalties", "_type", "_amount"))},
			{
				"present_days": "Int",
				"absent_unexcused_days": "Int",
				"day_off_overtime": "Float",
				"total_overtime_hours": "Float",
				"number_of_penalties": "Int",
				"penalty_type": "Small Text",
				"total_damage_amount": "Currency",
			},
		)
		for field in fields:
			if field["fieldtype"] != "Section Break":
				self.assertEqual(field["read_only"], 1, field["fieldname"])

	def test_patch_is_registered_after_post_model_sync(self):
		with open(frappe.get_app_path("one_fm", "patches.txt")) as f:
			text = f.read()
		self.assertGreater(
			text.index("one_fm.patches.v15_0.add_appraisal_processa_fields"), text.index("[post_model_sync]")
		)
		self.assertTrue(os.path.exists(frappe.get_app_path("one_fm", "patches", "v15_0", "add_appraisal_processa_fields.py")))

	def test_patch_creates_reviewed_state_with_success_style(self):
		from one_fm.patches.v15_0 import add_appraisal_processa_fields

		with patch.object(add_appraisal_processa_fields, "create_custom_fields") as create:
			existed = frappe.db.exists("Workflow State", "Reviewed")
			add_appraisal_processa_fields.execute()
			add_appraisal_processa_fields.execute()  # rerun must not fail or duplicate

		create.assert_called_with(get_appraisal_custom_fields(), update=True)
		self.assertTrue(frappe.db.exists("Workflow State", "Reviewed"))
		if not existed:
			self.assertEqual(frappe.db.get_value("Workflow State", "Reviewed", "style"), "Success")
