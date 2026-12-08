import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.remove_employee_daily_action_custom_fields import execute

DOCTYPE = "Employee Daily Action"
ROW = "TEST-EDA-REMOVE-CF"
CUSTOM_FIELDS = {
	"department_code": {"label": "Department Code", "fieldtype": "Data"},
	"workflow_state": {
		"label": "Workflow State",
		"fieldtype": "Link",
		"options": "Workflow State",
		"hidden": 1,
	},
}


class TestRemoveEmployeeDailyActionCustomFields(FrappeTestCase):
	def setUp(self):
		self.addCleanup(self.cleanup)

	def cleanup(self):
		frappe.db.delete(DOCTYPE, {"name": ROW})
		execute()
		# The patch's ALTER TABLE commits mid-test, so the class rollback cannot undo these rows.
		frappe.db.commit()

	def test_patch_removes_custom_fields_and_keeps_workflow_state(self):
		for fieldname, values in CUSTOM_FIELDS.items():
			# Custom Field validation rejects a standard fieldname, so insert directly.
			custom_field = frappe.get_doc(
				{"doctype": "Custom Field", "dt": DOCTYPE, "fieldname": fieldname, **values}
			)
			custom_field.name = f"{DOCTYPE}-{fieldname}"
			custom_field.db_insert()
		if not has_column("department_code"):
			frappe.db.sql_ddl(
				"ALTER TABLE `tabEmployee Daily Action` ADD COLUMN `department_code` varchar(140)"
			)
		self.assertTrue(has_column("department_code"))

		row = frappe.new_doc(DOCTYPE)
		row.name = ROW
		row.workflow_state = "Draft"
		row.db_insert()

		execute()

		for fieldname in CUSTOM_FIELDS:
			self.assertFalse(frappe.db.exists("Custom Field", f"{DOCTYPE}-{fieldname}"))
		self.assertFalse(has_column("department_code"))
		self.assertTrue(has_column("workflow_state"))
		self.assertEqual(frappe.db.get_value(DOCTYPE, ROW, "workflow_state"), "Draft")

		# A site without the Custom Fields, like production, is left unchanged.
		execute()
		self.assertFalse(has_column("department_code"))
		self.assertEqual(frappe.db.get_value(DOCTYPE, ROW, "workflow_state"), "Draft")


def has_column(fieldname):
	frappe.cache.hdel("table_columns", f"tab{DOCTYPE}")
	return frappe.db.has_column(DOCTYPE, fieldname)
