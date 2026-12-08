import frappe

CUSTOM_FIELDS = (
	"Employee Daily Action-department_code",
	"Employee Daily Action-workflow_state",
)


def execute():
	for name in CUSTOM_FIELDS:
		if frappe.db.exists("Custom Field", name):
			frappe.delete_doc("Custom Field", name)

	# Deleting a Custom Field leaves its column.
	if frappe.db.has_column("Employee Daily Action", "department_code"):
		frappe.db.sql_ddl("ALTER TABLE `tabEmployee Daily Action` DROP COLUMN `department_code`")
		frappe.cache.hdel("table_columns", "tabEmployee Daily Action")

	frappe.clear_cache(doctype="Employee Daily Action")
