import frappe

CUSTOM_FIELDS = (
	"Employee Daily Action-department_code",
	"Employee Daily Action-workflow_state",
)


def execute():
	# workflow_state is a standard field in the doctype JSON, and department_code is unused.
	# Deleting a Custom Field does not drop its DB column, so the column is dropped below.
	for name in CUSTOM_FIELDS:
		if frappe.db.exists("Custom Field", name):
			frappe.delete_doc("Custom Field", name, ignore_permissions=True)

	# Only department_code is dropped. The workflow_state column is a standard field and is kept.
	if frappe.db.has_column("Employee Daily Action", "department_code"):
		frappe.db.sql_ddl("ALTER TABLE `tabEmployee Daily Action` DROP COLUMN `department_code`")
		# Raw DDL does not refresh Frappe's cached column list, which has_column() reads.
		cache = frappe.cache() if callable(frappe.cache) else frappe.cache
		for key in ("tabEmployee Daily Action", "Employee Daily Action"):
			cache.hdel("table_columns", key)

	frappe.clear_cache(doctype="Employee Daily Action")
