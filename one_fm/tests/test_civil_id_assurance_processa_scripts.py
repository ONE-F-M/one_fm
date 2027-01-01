# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Set Civil ID Assurance Level process runs, and the removal of the daily job they replace.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

import json

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

from one_fm import utils
from one_fm.overrides import employee

JOB_PATH = "one_fm.utils.update_active_employees_assurance_level"
LEVEL = "custom_civil_id_assurance_level"
# Sorts after every real Employee id, so the picking starts at the rows of the test.
PREFIX = "ZZZ-CIVIL-"

SCRIPTS = {
	"Pick Employees For PACI Lookup": """# Picks the next employees to ask PACI about and puts them in the shape the PACI service expects.
# Checked every night: active employees with a Civil ID and an expiry date whose level is not High,
# and those with level High whose Civil ID has expired.
BATCH_SIZE = 100
STOP_AFTER_FAILURES = 2  # lookups in a row; the service is then taken as down until the next night

previous = task_data.get("batch_size") or 0
failures = task_data.get("lookup_failures") or 0
if previous:
	failures = failures + 1 if task_data.get("assurance_result") == "Failed" else 0

today = frappe.utils.getdate()
employees = frappe.get_all(
	"Employee",
	filters=[
		["status", "=", "Active"],
		["one_fm_civil_id", "not in", ["", "NONE"]],
		["civil_id_expiry_date", "is", "set"],
		["name", ">", task_data.get("last_employee") or ""],
	],
	or_filters=[["custom_civil_id_assurance_level", "!=", "High"], ["civil_id_expiry_date", "<=", today]],
	fields=["name as employee", "one_fm_civil_id", "custom_civil_id_assurance_level", "civil_id_expiry_date"],
	order_by="name asc",
	limit=BATCH_SIZE,
)
if failures >= STOP_AFTER_FAILURES:
	employees = []

result["civil_id_set"] = bool(employees)
result["batch_size"] = len(employees)
result["last_employee"] = employees[-1].employee if employees else ""
result["employees_json"] = frappe.as_json(
	[{**row, "civil_id_expiry_date": str(row.civil_id_expiry_date)} for row in employees], indent=None
)
result["lookup_failures"] = failures
result["paci_reply"] = None
""",
	"Read PACI Reply": """# Turns the PACI reply into one level per employee. No reply, or a reply without any level, is a failed lookup.
reply = task_data.get("paci_reply") or {}
rows = reply.get("levels") if isinstance(reply, dict) else None
levels = {}
for row in rows if isinstance(rows, list) else []:
	if row.get("employee") and row.get("customCivilIdAssuranceLevel"):
		levels[row["employee"]] = row["customCivilIdAssuranceLevel"]

result["levels"] = levels
result["assurance_result"] = "Received" if levels else "Failed"
result["employees_json"] = ""
result["paci_reply"] = None
""",
	"Set Assurance Level to None": """# First step of the nightly run: active employees without a Civil ID get the level None.
names = frappe.get_all(
	"Employee",
	filters=[["status", "=", "Active"], ["one_fm_civil_id", "in", ["", "NONE"]], ["custom_civil_id_assurance_level", "!=", "None"]],
	pluck="name",
)
if names:
	frappe.db.set_value("Employee", {"name": ["in", names]}, "custom_civil_id_assurance_level", "None")
result["set_to_none"] = len(names)
""",
	"Set Assurance Levels": """# Saves the level PACI returned (Low, Medium or High), only where it changed.
levels = task_data.get("levels") or {}
current = dict(
	frappe.get_all(
		"Employee", filters={"name": ["in", list(levels)]}, fields=["name", "custom_civil_id_assurance_level"], as_list=True
	)
)
changed = 0
for employee, level in levels.items():
	if employee in current and current[employee] != level:
		frappe.db.set_value("Employee", employee, "custom_civil_id_assurance_level", level)
		changed += 1
result["levels_changed"] = (task_data.get("levels_changed") or 0) + changed
""",
}

def run(script_name, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": None,
		"task_data": task_data,
		"result": result,
		"context_doctype": "",
		"context_docname": "",
		"bpmn_id": "test",
	}
	exec(SCRIPTS[script_name], namespace)
	return result


def make_employee(suffix, level=None, civil_id="288010112345", expires_in=30, status="Active"):
	"""A bare Employee row: only the fields the scripts read."""
	name = PREFIX + suffix
	frappe.get_doc(
		{
			"doctype": "Employee",
			"name": name,
			"employee": name,
			"employee_name": name,
			"status": status,
			"one_fm_civil_id": civil_id,
			"civil_id_expiry_date": None if expires_in is None else add_days(today(), expires_in),
			LEVEL: level,
		}
	).db_insert()
	return name


def level_of(name):
	return frappe.db.get_value("Employee", name, LEVEL)


class EmployeeRowsTestCase(FrappeTestCase):
	def setUp(self):
		frappe.db.delete("Employee", {"name": ["like", f"{PREFIX}%"]})


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestPickEmployees(EmployeeRowsTestCase):
	def pick(self, **task_data):
		result = run("Pick Employees For PACI Lookup", **{"last_employee": PREFIX, **task_data})
		return result, [row["employee"] for row in json.loads(result["employees_json"])]

	def test_low_medium_blank_and_expired_high_are_picked(self):
		expected = [
			make_employee("01", "Low"),
			make_employee("02", "Medium"),
			make_employee("03"),
			make_employee("04", "High", expires_in=-1),
		]
		make_employee("05", "High")
		make_employee("06", "Low", status="Left")
		make_employee("07", "Low", civil_id="")
		make_employee("08", "Low", civil_id="NONE")
		make_employee("09", "Low", expires_in=None)

		result, picked = self.pick()

		self.assertEqual(picked, expected)
		self.assertTrue(result["civil_id_set"])
		self.assertEqual(result["last_employee"], expected[-1])

	def test_expiry_date_is_sent_as_text(self):
		make_employee("01", "Low", expires_in=10)
		row = json.loads(self.pick()[0]["employees_json"])[0]
		self.assertEqual(row["civil_id_expiry_date"], str(add_days(today(), 10)))

	def test_250_employees_give_three_batches_and_each_comes_once(self):
		names = [make_employee(f"{i:03}", "Low") for i in range(250)]
		sizes, seen, data = [], [], {}
		for _ in range(4):
			result, picked = self.pick(**data)
			sizes.append(len(picked))
			seen += picked
			data = {**result, "assurance_result": "Received"}
			if not result["civil_id_set"]:
				break
			self.assertEqual(result["batch_size"], len(picked))

		self.assertEqual(sizes, [100, 100, 50, 0])
		self.assertEqual(seen, names)

	def test_two_failed_lookups_in_a_row_end_the_run(self):
		make_employee("01", "Low")
		result, picked = self.pick(batch_size=100, assurance_result="Failed", lookup_failures=0)
		self.assertEqual((picked, result["lookup_failures"]), ([PREFIX + "01"], 1))

		result, picked = self.pick(batch_size=100, assurance_result="Failed", lookup_failures=1)
		self.assertEqual(picked, [])
		self.assertFalse(result["civil_id_set"])

	def test_a_received_reply_resets_the_failures(self):
		make_employee("01", "Low")
		result, picked = self.pick(batch_size=100, assurance_result="Received", lookup_failures=1)
		self.assertEqual((picked, result["lookup_failures"]), ([PREFIX + "01"], 0))


class TestReadPaciReply(FrappeTestCase):
	def test_no_reply_empty_reply_and_reply_without_levels_are_failed(self):
		for reply in (None, {}, {"levels": []}, {"levels": None}, "error", {"levels": [{"employee": "E1"}]}):
			result = run("Read PACI Reply", paci_reply=reply)
			self.assertEqual((result["assurance_result"], result["levels"]), ("Failed", {}), reply)

	def test_levels_are_read_and_the_civil_ids_are_cleared(self):
		reply = {"levels": [{"employee": "E1", "customCivilIdAssuranceLevel": "High"}, {"employee": "E2"}]}
		result = run("Read PACI Reply", paci_reply=reply, employees_json="[...]")
		self.assertEqual(result["assurance_result"], "Received")
		self.assertEqual(result["levels"], {"E1": "High"})
		self.assertEqual((result["employees_json"], result["paci_reply"]), ("", None))


class TestSetAssuranceLevels(EmployeeRowsTestCase):
	def test_only_changed_levels_are_saved(self):
		changed, same, missing = make_employee("01", "Low"), make_employee("02", "Medium"), make_employee("03", "Low")
		stamp = frappe.db.get_value("Employee", same, "modified")

		result = run("Set Assurance Levels", levels={changed: "High", same: "Medium", "NO-SUCH": "Low"}, levels_changed=4)

		self.assertEqual([level_of(n) for n in (changed, same, missing)], ["High", "Medium", "Low"])
		self.assertEqual(frappe.db.get_value("Employee", same, "modified"), stamp)
		self.assertEqual(result["levels_changed"], 5)

	def test_a_failed_lookup_changes_nothing(self):
		name = make_employee("01", "Low")
		self.assertEqual(run("Set Assurance Levels", levels={})["levels_changed"], 0)
		self.assertEqual(level_of(name), "Low")


class TestSetAssuranceLevelToNone(EmployeeRowsTestCase):
	def test_active_employees_without_a_civil_id_get_none(self):
		blank, none = make_employee("01", "Low", civil_id=""), make_employee("02", civil_id="NONE")
		has_id, left = make_employee("03", "Low"), make_employee("04", "Low", civil_id="", status="Left")

		run("Set Assurance Level to None")

		self.assertEqual([level_of(n) for n in (blank, none, has_id, left)], ["None", "None", "Low", "Low"])


class TestCivilIdAssuranceLegacyJobRemoved(FrappeTestCase):
	def test_job_not_in_daily_scheduler_hooks(self):
		daily_jobs = frappe.get_hooks("scheduler_events").get("daily", [])
		self.assertNotIn(JOB_PATH, daily_jobs)

	def test_utils_functions_are_removed(self):
		for name in (
			"update_assurance_level_task",
			"call_to_get_assurance_level",
			"update_active_employees_assurance_level",
		):
			self.assertFalse(hasattr(utils, name), f"{name} still exists in one_fm.utils")

	def test_employee_override_functions_are_removed(self):
		for name in (
			"get_assurance_level_of_employee",
			"call_to_get_assurance_level",
			"update_active_employees_assurance_level",
		):
			self.assertFalse(hasattr(employee, name), f"{name} still exists in one_fm.overrides.employee")
