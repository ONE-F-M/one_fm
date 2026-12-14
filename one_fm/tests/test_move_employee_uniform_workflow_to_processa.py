import inspect
import os
from unittest.mock import patch

import frappe
from frappe.modules.patch_handler import get_patches_from_app
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.employee_uniform import get_employee_uniform_custom_fields
from one_fm.patches.v15_0 import move_employee_uniform_workflow_to_processa as patch_module
from one_fm.setup import custom_field as custom_field_setup
from one_fm.setup import workflow as workflow_setup

DOCTYPE = "Employee Uniform"
OTHER_DOCTYPE = "Note"
ACTION_MARKER = "TEST-EU-WF-ACTION"


class TestMoveEmployeeUniformWorkflowToProcessa(FrappeTestCase):
	def run_patch(self):
		# create_custom_fields commits, which would break the test rollback.
		with patch.object(patch_module, "create_custom_fields") as create_custom_fields:
			patch_module.execute()
		return create_custom_fields

	def create_workflow(self):
		if frappe.db.exists("Workflow", DOCTYPE):
			return
		for state in ("Draft", "Submitted"):
			if not frappe.db.exists("Workflow State", state):
				frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": state}).insert()
		if not frappe.db.exists("Workflow Action Master", "Submit"):
			frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": "Submit"}).insert()
		frappe.get_doc(
			{
				"doctype": "Workflow",
				"workflow_name": DOCTYPE,
				"document_type": DOCTYPE,
				"is_active": 1,
				"workflow_state_field": "workflow_state",
				"states": [
					{"state": "Draft", "doc_status": "0", "allow_edit": "System Manager"},
					{"state": "Submitted", "doc_status": "1", "allow_edit": "System Manager"},
				],
				"transitions": [
					{
						"state": "Draft",
						"action": "Submit",
						"next_state": "Submitted",
						"allowed": "System Manager",
					}
				],
			}
		).insert()

	def create_action(self, reference_doctype):
		action = frappe.get_doc(
			{
				"doctype": "Workflow Action",
				"reference_doctype": reference_doctype,
				"reference_name": f"{ACTION_MARKER}-{reference_doctype}",
				"workflow_state": "Draft",
				"status": "Open",
				"permitted_roles": [{"role": "System Manager"}],
			}
		)
		action.db_insert()
		for row in action.permitted_roles:
			row.parent = action.name
			row.parenttype = "Workflow Action"
			row.parentfield = "permitted_roles"
			row.db_insert()
		return action.name

	def test_patch_removes_the_workflow_and_runs_twice(self):
		self.create_workflow()

		self.run_patch()
		self.run_patch()

		self.assertFalse(frappe.db.exists("Workflow", DOCTYPE))

	def test_patch_runs_on_a_site_that_never_had_the_workflow(self):
		frappe.delete_doc("Workflow", DOCTYPE, ignore_missing=True, force=True)

		self.run_patch()

		self.assertFalse(frappe.db.exists("Workflow", DOCTYPE))

	def test_patch_removes_employee_uniform_workflow_actions_only(self):
		own = self.create_action(DOCTYPE)
		other = self.create_action(OTHER_DOCTYPE)

		self.run_patch()

		self.assertFalse(frappe.db.exists("Workflow Action", own))
		self.assertFalse(frappe.db.exists("Workflow Action Permitted Role", {"parent": own}))
		self.assertTrue(frappe.db.exists("Workflow Action", other))
		self.assertTrue(frappe.db.exists("Workflow Action Permitted Role", {"parent": other}))

	def test_patch_ships_the_workflow_state_field(self):
		create_custom_fields = self.run_patch()

		create_custom_fields.assert_called_once_with(get_employee_uniform_custom_fields())
		field = get_employee_uniform_custom_fields()[DOCTYPE][0]
		self.assertEqual(
			(field["fieldname"], field["fieldtype"], field["options"], field["allow_on_submit"]),
			("workflow_state", "Link", "Workflow State", 1),
		)
		self.assertIn(DOCTYPE, custom_field_setup.get_custom_fields())

	def test_the_old_workflow_patch_and_file_are_gone(self):
		patches = [line.split()[0] for line in get_patches_from_app("one_fm")]

		self.assertNotIn("one_fm.patches.v15_0.add_employee_uniform_workflow", patches)
		self.assertIn("one_fm.patches.v15_0.move_employee_uniform_workflow_to_processa", patches)
		self.assertNotIn("employee_uniform.json", inspect.getsource(workflow_setup))
		self.assertFalse(
			os.path.exists(frappe.get_app_path("one_fm", "custom", "workflow", "employee_uniform.json"))
		)
