# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Appraisal Lifecycle process runs, and the Python around them.

The scripts live on the site and move between sites with the process export, so their bodies
are mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted from
the reviewed one.
"""

import os
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.appraisal import get_appraisal_custom_fields
from one_fm.overrides.appraisal import AppraisalOverride

SITE_RULES = "one_fm.one_fm.processa_rules.site_rules"

SCRIPTS = {
	"Appraisal - Calculate Attendance Summary": """# Present and unexcused absent days, day-off overtime and total overtime hours for the period.
# Over-Time roster rows are second shifts, so they add hours but not present days.
rows = frappe.get_all(
	"Attendance",
	filters={
		"employee": doc.employee,
		"docstatus": 1,
		"attendance_date": ["between", [task_data.get("period_start"), task_data.get("period_end")]],
	},
	fields=["attendance_date", "status", "roster_type", "day_off_ot", "working_hours"],
	limit_page_length=0,
)

present_dates = set()
absent_dates = set()
day_off_overtime = 0.0
total_overtime = 0.0
for row in rows:
	hours = row.working_hours or 0
	if row.roster_type == "Over-Time":
		total_overtime += hours
		continue
	if row.day_off_ot:
		day_off_overtime += hours
		total_overtime += hours
	if row.status in ("Present", "Work From Home"):
		present_dates.add(row.attendance_date)
	elif row.status == "Absent":
		absent_dates.add(row.attendance_date)

values = {
	"present_days": len(present_dates),
	"absent_unexcused_days": len(absent_dates),
	"day_off_overtime": round(day_off_overtime, 2),
	"total_overtime_hours": round(total_overtime, 2),
}
frappe.db.set_value("Appraisal", doc.name, values, update_modified=False)
result.update(values)
""",
	"Appraisal - Calculate Goal Score": """# KRA goal completion: average progress of the employee's goals for the KRA in the cycle.
# Child goals count (One FM cascades a manager's goal into child goals of other employees).
# AppraisalOverride.set_goal_score calls kra_goal_completion on every save and on every Goal update.


def kra_goal_completion(employee, appraisal_cycle, kra):
	values = frappe.get_all(
		"Goal",
		filters={
			"employee": employee,
			"appraisal_cycle": appraisal_cycle,
			"kra": kra,
			"status": ["!=", "Archived"],
		},
		pluck="progress",
		limit_page_length=0,
	)
	values = [v for v in values if v is not None]  # same as SQL AVG, which skips NULL
	return sum(values) / len(values) if values else 0


if bpmn_id:
	appraisal = frappe.get_doc("Appraisal", context_docname)
	appraisal.set_goal_score(update=True)
	result["goal_score_percentage"] = appraisal.goal_score_percentage
	result["final_score"] = appraisal.final_score
""",
	"Appraisal - Fetch Attendance Data": """# Appraisal period comes from the Appraisal Cycle: Appraisal.start_date/end_date are blank on every record.
period = frappe.db.get_value("Appraisal Cycle", doc.appraisal_cycle, ["start_date", "end_date"], as_dict=True) or {}
start_date, end_date = period.get("start_date"), period.get("end_date")

count = 0
if start_date and end_date:
	count = frappe.db.count(
		"Attendance",
		{"employee": doc.employee, "docstatus": 1, "attendance_date": ["between", [start_date, end_date]]},
	)

result["period_start"] = str(start_date or "")
result["period_end"] = str(end_date or "")
result["attendance_count"] = count
result["attendance_data_found"] = count > 0
""",
	"Appraisal - Fetch Penalty Data": """# Accepted penalties issued to the employee inside the appraisal period.
start_date, end_date = task_data.get("period_start"), task_data.get("period_end")

names = []
if start_date and end_date:
	names = frappe.get_all(
		"Penalty",
		filters={
			"recipient_employee": doc.employee,
			"workflow_state": "Penalty Accepted",
			"penalty_issuance_time": ["between", [f"{start_date} 00:00:00", f"{end_date} 23:59:59"]],
		},
		pluck="name",
		limit_page_length=0,
	)

result["penalty_names"] = names
result["penalty_data_found"] = bool(names)
""",
	"Appraisal - Get Employee Project and Site": """# The appraised employee's primary project and site from the Employee record.
values = frappe.db.get_value("Employee", doc.employee, ["project", "site"], as_dict=True) or {}

result["primary_project"] = values.get("project") or ""
result["primary_site"] = values.get("site") or ""
""",
	"Appraisal - Identify Site Supervisor": """# Site Supervisor of the employee's site; Reports To when the site has none. Never throws:
# with no supervisor the Supervisor Input task stays open to HR Users.
supervisor = ""
site = task_data.get("primary_site")
if site:
	supervisor = frappe.db.get_value("Operations Site", site, "site_supervisor") or ""
if not supervisor or supervisor == doc.employee:
	supervisor = frappe.db.get_value("Employee", doc.employee, "reports_to") or ""

supervisor_user = frappe.db.get_value("Employee", supervisor, "user_id") if supervisor else ""

frappe.db.set_value(
	"Appraisal",
	doc.name,
	{"site_supervisor": supervisor or None, "site_supervisor_user": supervisor_user or None},
	update_modified=False,
)

result["site_supervisor"] = supervisor
result["site_supervisor_user"] = supervisor_user or ""
""",
	"Appraisal - Populate Penalty Fields": """# Number of penalties, their types and the total damage amount.
names = task_data.get("penalty_names") or []

types = frappe.get_all(
	"Penalty Issuance Details",
	filters={"parenttype": "Penalty", "parent": ["in", names]},
	pluck="penalty_type",
	limit_page_length=0,
)
damage = frappe.get_all("Penalty", filters={"name": ["in", names]}, pluck="damage_amount", limit_page_length=0)

values = {
	"number_of_penalties": len(names),
	"penalty_type": ", ".join(sorted({t for t in types if t})),
	"total_damage_amount": sum(d or 0 for d in damage),
}
frappe.db.set_value("Appraisal", doc.name, values, update_modified=False)
result.update(values)
""",
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": "Appraisal",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	exec(SCRIPTS[script_name], namespace)
	return result


def appraisal_doc():
	return frappe._dict(name="APR-TEST-1", employee="HR-EMP-TEST-1", appraisal_cycle="CYCLE-TEST-1")


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestCalculateAttendanceSummary(FrappeTestCase):
	def summarise(self, rows):
		rows = [frappe._dict(r) for r in rows]
		with patch.object(frappe, "get_all", return_value=rows) as get_all, patch.object(frappe.db, "set_value") as set_value:
			result = run(
				"Appraisal - Calculate Attendance Summary",
				appraisal_doc(),
				period_start="2026-01-01",
				period_end="2026-03-31",
			)
		return result, get_all, set_value

	def test_counts_present_absent_and_overtime(self):
		result, get_all, set_value = self.summarise(
			[
				{"attendance_date": "2026-01-01", "status": "Present", "roster_type": "Basic", "day_off_ot": 0, "working_hours": 8},
				{"attendance_date": "2026-01-01", "status": "Present", "roster_type": "Over-Time", "day_off_ot": 0, "working_hours": 4},
				{"attendance_date": "2026-01-02", "status": "Present", "roster_type": "Basic", "day_off_ot": 1, "working_hours": 6.5},
				{"attendance_date": "2026-01-03", "status": "Absent", "roster_type": "Basic", "day_off_ot": 0, "working_hours": 0},
				{"attendance_date": "2026-01-03", "status": "Absent", "roster_type": "Basic", "day_off_ot": 0, "working_hours": None},
				{"attendance_date": "2026-01-04", "status": "Work From Home", "roster_type": "Basic", "day_off_ot": 0, "working_hours": 8},
			]
		)

		expected = {"present_days": 3, "absent_unexcused_days": 1, "day_off_overtime": 6.5, "total_overtime_hours": 10.5}
		self.assertEqual(result, expected)
		set_value.assert_called_once_with("Appraisal", "APR-TEST-1", expected, update_modified=False)
		filters = get_all.call_args.kwargs["filters"]
		self.assertEqual(filters["attendance_date"], ["between", ["2026-01-01", "2026-03-31"]])
		self.assertEqual(filters["docstatus"], 1)

	def test_over_time_row_alone_adds_hours_but_no_present_day(self):
		result, _get_all, _set_value = self.summarise(
			[{"attendance_date": "2026-01-01", "status": "Present", "roster_type": "Over-Time", "day_off_ot": 0, "working_hours": 4}]
		)
		self.assertEqual((result["present_days"], result["total_overtime_hours"]), (0, 4))


class TestCalculateGoalScore(FrappeTestCase):
	def rules(self):
		namespace = {"frappe": frappe, "doc": frappe._dict(), "task_data": {}, "result": {}, "context_doctype": "", "context_docname": "", "bpmn_id": ""}
		exec(SCRIPTS["Appraisal - Calculate Goal Score"], namespace)
		return namespace

	def test_average_skips_null_progress_and_excludes_archived_only(self):
		with patch.object(frappe, "get_all", return_value=[80, None, 40]) as get_all:
			completion = self.rules()["kra_goal_completion"]("HR-EMP-TEST-1", "CYCLE-TEST-1", "KRA-1")

		self.assertEqual(completion, 60)
		filters = get_all.call_args.kwargs["filters"]
		self.assertEqual(
			filters,
			{"employee": "HR-EMP-TEST-1", "appraisal_cycle": "CYCLE-TEST-1", "kra": "KRA-1", "status": ["!=", "Archived"]},
		)
		# Child goals count: no parent_goal filter.
		self.assertNotIn("parent_goal", filters)

	def test_no_goals_gives_zero(self):
		with patch.object(frappe, "get_all", return_value=[None]):
			self.assertEqual(self.rules()["kra_goal_completion"]("E", "C", "K"), 0)

	def test_site_rules_load_does_not_run_the_map_step(self):
		with patch.object(frappe, "get_doc") as get_doc:
			self.rules()
		get_doc.assert_not_called()

	def test_map_step_saves_the_goal_score(self):
		appraisal = MagicMock(goal_score_percentage=70, final_score=3.5)
		with patch.object(frappe, "get_doc", return_value=appraisal) as get_doc:
			result = run("Appraisal - Calculate Goal Score", appraisal_doc())

		get_doc.assert_called_once_with("Appraisal", "APR-TEST-1")
		appraisal.set_goal_score.assert_called_once_with(update=True)
		self.assertEqual(result, {"goal_score_percentage": 70, "final_score": 3.5})


class TestPenaltyScripts(FrappeTestCase):
	def test_fetch_counts_only_accepted_penalties_inside_the_cycle(self):
		with patch.object(frappe, "get_all", return_value=["PEN-1", "PEN-2"]) as get_all:
			result = run("Appraisal - Fetch Penalty Data", appraisal_doc(), period_start="2026-01-01", period_end="2026-03-31")

		self.assertEqual(result, {"penalty_names": ["PEN-1", "PEN-2"], "penalty_data_found": True})
		self.assertEqual(
			get_all.call_args.kwargs["filters"],
			{
				"recipient_employee": "HR-EMP-TEST-1",
				"workflow_state": "Penalty Accepted",
				"penalty_issuance_time": ["between", ["2026-01-01 00:00:00", "2026-03-31 23:59:59"]],
			},
		)

	def test_fetch_without_a_period_finds_nothing(self):
		with patch.object(frappe, "get_all") as get_all:
			result = run("Appraisal - Fetch Penalty Data", appraisal_doc(), period_start="", period_end="")
		get_all.assert_not_called()
		self.assertEqual(result, {"penalty_names": [], "penalty_data_found": False})

	def test_populate_joins_distinct_types_and_sums_damage(self):
		def get_all(doctype, **kwargs):
			if doctype == "Penalty Issuance Details":
				return ["Late", "Absent", "Late", None]
			return [10, None, 5.5]

		with patch.object(frappe, "get_all", side_effect=get_all), patch.object(frappe.db, "set_value") as set_value:
			result = run("Appraisal - Populate Penalty Fields", appraisal_doc(), penalty_names=["PEN-1", "PEN-2", "PEN-3"])

		expected = {"number_of_penalties": 3, "penalty_type": "Absent, Late", "total_damage_amount": 15.5}
		self.assertEqual(result, expected)
		set_value.assert_called_once_with("Appraisal", "APR-TEST-1", expected, update_modified=False)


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
		averages = {"KRA-1": 80.0, "KRA-2": 50.0, "KRA-3": 0}
		calls = []

		def kra_goal_completion(employee, appraisal_cycle, kra):
			calls.append((employee, appraisal_cycle, kra))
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
		self.assertEqual((empty.goal_completion, empty.goal_score), (0, 0))
		self.assertEqual(calls, [("HR-EMP-TEST-1", "CYCLE-TEST-1", k) for k in ("KRA-1", "KRA-2", "KRA-3")])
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
