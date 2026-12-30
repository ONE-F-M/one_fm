import frappe

METHOD = "one_fm.overrides.todo.sync_google_tasks_with_todos"


def execute():
	"""Stop the old Python Google Task sync cron (Process Task P-TASK-2025-00002, every 5 minutes).

	The Processa map "Sync Google Task to ERPNext ToDo - v2" now runs the same all-users sync,
	so both ran side by side and wrote to the same ToDos. The Process Task is deactivated
	rather than deleted, so it can be switched back on from its form if the map is ever rolled
	back. Inactive Process Tasks get no Scheduled Job Type back from the after_migrate rebuild.
	"""
	for name in frappe.get_all("Process Task", filters={"method": METHOD, "is_active": 1}, pluck="name"):
		frappe.db.set_value("Process Task", name, "is_active", 0)
	for name in frappe.get_all("Scheduled Job Type", filters={"method": METHOD}, pluck="name"):
		frappe.delete_doc("Scheduled Job Type", name, ignore_permissions=True, delete_permanently=1)
