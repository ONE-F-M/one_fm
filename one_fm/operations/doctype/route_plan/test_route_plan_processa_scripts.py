# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Route Plan Lifecycle process runs as script tasks, and the
update_route_plan_status fallback for plans with no running instance.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.grd.processa import active_instance
from one_fm.one_fm.page.transportation_schedule.transportation_schedule import update_route_plan_status
from one_fm.operations.doctype.route_plan_assignment.test_route_plan_assignment import make_route_plan

# The Processa engine commits when an instance starts, and the endpoint commits; keep the
# test records inside the rolled-back transaction.
NO_COMMIT = patch("frappe.db.commit")

SCRIPTS = {
	"Assign Route Plan Step": """# The plan status task goes to every Transportation Supervisor.
result["assigned_user"] = ""
result["assigned_role"] = "Transportation Supervisor"
""",
	"Check Route Plan Status Action": """# Activate needs a Draft plan, Return To Draft an Active plan, Expire a Draft or Active plan.
# These are the buttons the Transportation Schedule shows for each status.
# The status is read fresh: activating another plan moves this one back to Draft.
# Sets result["step_valid"]; on False the process reopens the Route Plan Status task.
allowed = {"Activate": ("Draft",), "Return To Draft": ("Active",), "Expire": ("Draft", "Active")}
action = task_data.get("action") or ""
status = frappe.db.get_value("Route Plan", doc.name, "status") or "Draft"
result["step_valid"] = status in allowed.get(action, ())
if not result["step_valid"]:
	frappe.msgprint(
		frappe._("Route Plan {0} is {1}, so {2} is not possible.").format(doc.name, status, action),
		title=frappe._("Cannot Change Status"),
		indicator="red",
	)
""",
	"Activate Route Plan": """# Only one Route Plan can be Active: every other Active plan goes back to Draft, then this one
# becomes Active. Ported from update_route_plan_status in the Transportation Schedule page.
# Safe to retry: both writes set a fixed value.
for name in frappe.get_all("Route Plan", filters={"status": "Active", "name": ["!=", doc.name]}, pluck="name"):
	frappe.db.set_value("Route Plan", name, "status", "Draft")
frappe.db.set_value("Route Plan", doc.name, "status", "Active")
result["route_plan_status"] = "Active"
""",
}


def setUpModule():
	NO_COMMIT.start()


def tearDownModule():
	NO_COMMIT.stop()


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": "Route Plan",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	with patch("frappe.msgprint"):
		exec(SCRIPTS[script_name], namespace)
	return result


def status(plan):
	return frappe.db.get_value("Route Plan", plan, "status")


def end_instances(plan):
	frappe.db.set_value(
		"BPMN Process Instance",
		{"context_doctype": "Route Plan", "context_docname": plan, "status": "Active"},
		"status",
		"Cancelled",
	)


def start_instance(plan):
	"""A running instance for the plan, whether or not the map is deployed on this site."""
	if not active_instance("Route Plan", plan):
		frappe.get_doc(
			{
				"doctype": "BPMN Process Instance",
				"name": frappe.generate_hash(length=10),
				"status": "Active",
				"context_doctype": "Route Plan",
				"context_docname": plan,
			}
		).db_insert()


class RoutePlanTestCase(FrappeTestCase):
	def setUp(self):
		frappe.db.set_value("Route Plan", {"status": "Active"}, "status", "Draft")


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestAssignRoutePlanStep(FrappeTestCase):
	def test_task_goes_to_transportation_supervisors(self):
		result = run("Assign Route Plan Step", frappe._dict(name="RP-TEST"))
		self.assertEqual(result, {"assigned_user": "", "assigned_role": "Transportation Supervisor"})


class TestActivateRoutePlan(RoutePlanTestCase):
	def test_plan_becomes_active_and_the_other_active_plan_goes_to_draft(self):
		previous = make_route_plan(status="Active")
		plan = make_route_plan()
		doc = frappe.get_doc("Route Plan", plan)

		result = run("Activate Route Plan", doc)
		self.assertEqual(result["route_plan_status"], "Active")
		self.assertEqual((status(plan), status(previous)), ("Active", "Draft"))

		run("Activate Route Plan", doc)
		self.assertEqual((status(plan), status(previous)), ("Active", "Draft"))


class TestCheckRoutePlanStatusAction(RoutePlanTestCase):
	def allowed(self, plan_status):
		plan = make_route_plan()
		frappe.db.set_value("Route Plan", plan, "status", plan_status)
		doc = frappe._dict(name=plan)
		return {
			action
			for action in ("Activate", "Return To Draft", "Expire", "")
			if run("Check Route Plan Status Action", doc, action=action)["step_valid"]
		}

	def test_draft_allows_activate_and_expire(self):
		self.assertEqual(self.allowed("Draft"), {"Activate", "Expire"})

	def test_active_allows_return_to_draft_and_expire(self):
		self.assertEqual(self.allowed("Active"), {"Return To Draft", "Expire"})

	def test_expired_allows_nothing(self):
		self.assertEqual(self.allowed("Expired"), set())


class TestUpdateRoutePlanStatus(RoutePlanTestCase):
	def test_refuses_a_plan_with_a_running_instance(self):
		plan = make_route_plan()
		start_instance(plan)
		with self.assertRaises(frappe.ValidationError):
			update_route_plan_status(plan, "Expired")
		self.assertEqual(status(plan), "Draft")

	def test_changes_a_plan_with_no_instance(self):
		previous = make_route_plan(status="Active")
		plan = make_route_plan()
		end_instances(plan)

		update_route_plan_status(plan, "Active")
		self.assertEqual((status(plan), status(previous)), ("Active", "Draft"))
