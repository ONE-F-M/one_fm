import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.remove_employee_daily_action_custom_fields import execute

DOCTYPE = "Employee Daily Action"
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
		self.row_name = "TEST-EDA-WI005271"
		self.cleanup()

	def tearDown(self):
		self.cleanup()

	@staticmethod
	def has_column(fieldname):
		# Read the live table definition so a stale column cache cannot hide the result.
		columns = frappe.db.sql("SHOW COLUMNS FROM `tabEmployee Daily Action`", pluck="Field")
		return fieldname in columns

	def cleanup(self):
		frappe.db.delete(DOCTYPE, {"name": self.row_name})
		for fieldname in CUSTOM_FIELDS:
			name = f"{DOCTYPE}-{fieldname}"
			if frappe.db.exists("Custom Field", name):
				frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)
		frappe.clear_cache(doctype=DOCTYPE)

	def test_patch_removes_custom_fields_and_keeps_workflow_state(self):
		for fieldname, values in CUSTOM_FIELDS.items():
			# Insert directly: Custom Field validation refuses workflow_state because it is
			# already a standard field, which is exactly how the BA site got into this state.
			custom_field = frappe.get_doc(
				{"doctype": "Custom Field", "dt": DOCTYPE, "fieldname": fieldname, **values}
			)
			custom_field.name = f"{DOCTYPE}-{fieldname}"
			custom_field.db_insert()
		frappe.clear_cache(doctype=DOCTYPE)

		# The department_code column is normally created by the Custom Field; add it here.
		if not self.has_column("department_code"):
			frappe.db.sql_ddl("ALTER TABLE `tabEmployee Daily Action` ADD COLUMN `department_code` varchar(140)")
		# Raw DDL does not refresh Frappe's cached column list, which has_column() reads.
		cache = frappe.cache() if callable(frappe.cache) else frappe.cache
		for key in ("tabEmployee Daily Action", DOCTYPE):
			cache.hdel("table_columns", key)
		frappe.clear_cache(doctype=DOCTYPE)
		self.assertTrue(frappe.db.has_column(DOCTYPE, "department_code"))

		# Insert directly so required fields and links on the doctype do not get in the way.
		row = frappe.new_doc(DOCTYPE)
		row.name = self.row_name
		row.workflow_state = "Draft"
		row.db_insert()

		for fieldname in CUSTOM_FIELDS:
			self.assertTrue(frappe.db.exists("Custom Field", f"{DOCTYPE}-{fieldname}"))

		execute()

		for fieldname in CUSTOM_FIELDS:
			self.assertFalse(frappe.db.exists("Custom Field", f"{DOCTYPE}-{fieldname}"))
		self.assertFalse(self.has_column("department_code"), "department_code column still exists")
		self.assertTrue(self.has_column("workflow_state"))
		self.assertEqual(frappe.db.get_value(DOCTYPE, self.row_name, "workflow_state"), "Draft")

		# Second run (a site without the Custom Fields) must do nothing and raise nothing.
		execute()
		self.assertFalse(self.has_column("department_code"))
		self.assertTrue(self.has_column("workflow_state"))
		self.assertEqual(frappe.db.get_value(DOCTYPE, self.row_name, "workflow_state"), "Draft")
