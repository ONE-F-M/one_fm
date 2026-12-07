# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import json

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
