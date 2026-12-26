# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-006051: Employee field clean-up, one removed field at a time.

Each removed field gets the same four checks: it is no longer defined (so the patches that
re-run the whole Employee set cannot bring it back), nothing is placed after it, the field
order no longer names it, and no other DocType still fetches from it.
"""

import json
import os

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.employee import get_employee_custom_fields
from one_fm.custom.property_setter.employee import get_employee_properties

# Every Employee field this work item has removed so far.
REMOVED_FIELDS = ("one_fm_duration_of_work_permit", "workflow_state")


class TestRemovedEmployeeFields(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.fields = {f["fieldname"]: f for f in get_employee_custom_fields()["Employee"]}

	def test_removed_fields_are_not_defined(self):
		for fieldname in REMOVED_FIELDS:
			self.assertNotIn(fieldname, self.fields)

	def test_nothing_is_placed_after_a_removed_field(self):
		# Frappe moves a field whose insert_after is missing to the end of the form, silently.
		for fieldname, field in self.fields.items():
			self.assertNotIn(field.get("insert_after"), REMOVED_FIELDS, msg=fieldname)

	def test_field_order_does_not_list_removed_fields(self):
		order = [p for p in get_employee_properties() if p.get("property") == "field_order"]
		self.assertTrue(order, "Employee has no field_order property setter any more")
		for setter in order:
			for fieldname in REMOVED_FIELDS:
				self.assertNotIn(f'"{fieldname}"', setter["value"], msg=fieldname)

	def test_no_doctype_in_the_app_fetches_a_removed_field(self):
		app_path = frappe.get_app_path("one_fm")
		fetches = {f"employee.{fieldname}" for fieldname in REMOVED_FIELDS}
		for root, _dirs, files in os.walk(app_path):
			if os.sep + "doctype" + os.sep not in root + os.sep:
				continue
			for name in files:
				if not name.endswith(".json"):
					continue
				with open(os.path.join(root, name)) as f:
					try:
						doc = json.load(f)
					except ValueError:
						continue
				if not isinstance(doc, dict) or doc.get("doctype") != "DocType":
					continue
				for df in doc.get("fields", []):
					self.assertNotIn(df.get("fetch_from"), fetches, msg=f"{doc['name']}.{df.get('fieldname')}")


class TestDurationOfWorkPermitPatch(FrappeTestCase):
	def test_patch_deletes_the_custom_field_and_keeps_the_column(self):
		from one_fm.patches.v15_0.remove_employee_duration_of_work_permit import CUSTOM_FIELD, execute

		if not frappe.db.exists("Custom Field", CUSTOM_FIELD):
			frappe.get_doc(
				{
					"doctype": "Custom Field",
					"dt": "Employee",
					"fieldname": "one_fm_duration_of_work_permit",
					"fieldtype": "Float",
					"label": "Duration of Work Permit (in Years)",
				}
			).insert(ignore_permissions=True)

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", CUSTOM_FIELD))
		self.assertIsNone(frappe.get_meta("Employee").get_field("one_fm_duration_of_work_permit"))
		# The stored values stay: on_trash does not drop the column.
		self.assertTrue(frappe.db.has_column("Employee", "one_fm_duration_of_work_permit"))

	def test_patch_runs_twice_without_error(self):
		from one_fm.patches.v15_0.remove_employee_duration_of_work_permit import execute

		execute()
		execute()


class TestWorkflowStatePatch(FrappeTestCase):
	def setUp(self):
		from one_fm.patches.v15_0.remove_employee_workflow_state import CUSTOM_FIELD

		self.custom_field = CUSTOM_FIELD
		if not frappe.db.exists("Custom Field", CUSTOM_FIELD):
			frappe.get_doc(
				{
					"doctype": "Custom Field",
					"dt": "Employee",
					"fieldname": "workflow_state",
					"fieldtype": "Link",
					"options": "Workflow State",
					"label": "Workflow State",
					"hidden": 1,
				}
			).insert(ignore_permissions=True)

	def test_patch_deletes_the_custom_field_and_keeps_the_column(self):
		from one_fm.patches.v15_0.remove_employee_workflow_state import execute

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", self.custom_field))
		self.assertIsNone(frappe.get_meta("Employee").get_field("workflow_state"))
		self.assertTrue(frappe.db.has_column("Employee", "workflow_state"))

	def test_patch_leaves_the_field_when_employee_has_a_workflow(self):
		from unittest.mock import patch

		from one_fm.patches.v15_0 import remove_employee_workflow_state as module

		real_exists = frappe.db.exists

		def exists(doctype, *args, **kwargs):
			if doctype == "Workflow":
				return "Employee Workflow"
			return real_exists(doctype, *args, **kwargs)

		with patch.object(module.frappe.db, "exists", side_effect=exists):
			module.execute()

		self.assertTrue(frappe.db.exists("Custom Field", self.custom_field))

	def test_patch_runs_twice_without_error(self):
		from one_fm.patches.v15_0.remove_employee_workflow_state import execute

		execute()
		execute()
