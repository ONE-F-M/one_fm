# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Asset Maintenance Request process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

GS_ADMIN_TASK = "Assigning Asset Maintenance Request by GS Admin"

SCRIPTS = {
	"Asset Repair - Assign GS Admin": """# The GS Admin task goes to the employee on the Process Task below (the rule of the old
# Assignment Rule "Assign to GS Admin-Asset Repair"). Change the employee on that Process Task,
# or change this script, to send the task to someone else.
TASK = "Assigning Asset Maintenance Request by GS Admin"

user = frappe.db.get_value(
	"Process Task",
	{"task": TASK, "erp_document": "Asset Repair", "is_active": 1},
	"employee_user",
)
if not user:
	frappe.throw(_("Set an active employee with a user on Process Task {0}.").format(TASK))

result["assigned_user"] = user
""",
	"Asset Repair - Assign Warehouse Supervisor": """# The repair task goes to the first active Warehouse Supervisor of the request's company.
filters = {"designation": "Warehouse Supervisor", "status": "Active", "user_id": ["is", "set"]}
if doc.get("company"):
	filters["company"] = doc.company

supervisors = frappe.get_all(
	"Employee",
	filters=filters,
	fields=["user_id"],
	order_by="creation asc",
	limit_page_length=1,
)
if not supervisors:
	frappe.throw(_("No active Warehouse Supervisor with a user was found."))

result["assigned_user"] = supervisors[0].user_id
""",
}


def run(script_name, doc):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	exec(
		SCRIPTS[script_name],
		{
			"frappe": frappe,
			"_": frappe._,
			"doc": doc,
			"task_data": {},
			"result": result,
			"context_doctype": "Asset Repair",
			"context_docname": doc.name,
			"bpmn_id": "test",
		},
	)
	return result


def repair(**values):
	doc = frappe._dict(name="ACC-ASR-TEST", company="Test Company")
	doc.update(values)
	return doc


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestAssignGSAdmin(FrappeTestCase):
	def test_active_task_user_is_assigned(self):
		with patch("frappe.db.get_value", return_value="gs.admin@example.com") as get_value:
			result = run("Asset Repair - Assign GS Admin", repair())
		self.assertEqual(result["assigned_user"], "gs.admin@example.com")
		filters = get_value.call_args.args[1]
		self.assertEqual(filters, {"task": GS_ADMIN_TASK, "erp_document": "Asset Repair", "is_active": 1})

	def test_no_user_throws(self):
		with patch("frappe.db.get_value", return_value=None):
			with self.assertRaises(frappe.ValidationError):
				run("Asset Repair - Assign GS Admin", repair())


class TestAssignWarehouseSupervisor(FrappeTestCase):
	def test_oldest_active_supervisor_of_the_company_is_assigned(self):
		rows = [frappe._dict(user_id="oldest.ws@example.com")]
		with patch("frappe.get_all", return_value=rows) as get_all:
			result = run("Asset Repair - Assign Warehouse Supervisor", repair(company="Acme"))
		self.assertEqual(result["assigned_user"], "oldest.ws@example.com")
		kwargs = get_all.call_args.kwargs
		self.assertEqual(kwargs["filters"]["company"], "Acme")
		self.assertEqual(kwargs["filters"]["status"], "Active")
		self.assertEqual(kwargs["filters"]["user_id"], ["is", "set"])
		self.assertEqual(kwargs["order_by"], "creation asc")
		self.assertEqual(kwargs["limit_page_length"], 1)

	def test_a_request_without_company_looks_in_every_company(self):
		rows = [frappe._dict(user_id="oldest.ws@example.com")]
		with patch("frappe.get_all", return_value=rows) as get_all:
			run("Asset Repair - Assign Warehouse Supervisor", repair(company=None))
		self.assertNotIn("company", get_all.call_args.kwargs["filters"])

	def test_none_found_throws(self):
		with patch("frappe.get_all", return_value=[]):
			with self.assertRaises(frappe.ValidationError):
				run("Asset Repair - Assign Warehouse Supervisor", repair())


class TestMoveAssetRepairLifecyclePatch(FrappeTestCase):
	def test_patch_retires_workflow_and_rules_and_lets_employee_create(self):
		from one_fm.patches.v15_0.move_asset_repair_lifecycle_to_processa import execute

		execute()

		if frappe.db.exists("Workflow", "Asset Repair"):
			self.assertEqual(frappe.db.get_value("Workflow", "Asset Repair", "is_active"), 0)
		for rule in ("Assign to GS Admin-Asset Repair", "Assign Warehouse Supervisor-Asset Repair"):
			if frappe.db.exists("Assignment Rule", rule):
				self.assertEqual(frappe.db.get_value("Assignment Rule", rule, "disabled"), 1)

		perm = frappe.db.get_value(
			"Custom DocPerm",
			{"parent": "Asset Repair", "role": "Employee", "permlevel": 0, "if_owner": 0},
			["read", "write", "create"],
			as_dict=True,
		)
		self.assertTrue(perm, "Employee has no Custom DocPerm on Asset Repair")
		self.assertEqual((perm.read, perm.write, perm.create), (1, 1, 1))

		perm = frappe.db.get_value(
			"Custom DocPerm",
			{"parent": "Asset Repair", "role": "Warehouse Supervisor", "permlevel": 0, "if_owner": 0},
			["read", "write", "submit"],
			as_dict=True,
		)
		self.assertTrue(perm, "Warehouse Supervisor has no Custom DocPerm on Asset Repair")
		self.assertEqual((perm.read, perm.write, perm.submit), (1, 1, 1))

		if frappe.db.exists("Process Task", {"task": "Assigning Warehouse Supervisor to Asset Maintenance Request"}):
			self.assertEqual(
				frappe.db.get_value("Process Task", {"task": "Assigning Warehouse Supervisor to Asset Maintenance Request"}, "is_active"), 0
			)

		# The patch can run again.
		execute()
