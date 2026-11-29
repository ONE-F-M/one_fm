import frappe

# The 01:00 leave resumption status job runs as the Processa timer process
# initiate_end_leave_resumption_77fa3eed. Retire the old Process Task and its job type.
PROCESS_TASK = "P-TASK-2026-00011"
SCHEDULED_JOB_TYPE = "leave_application.update_employee_status_after_leave"


def execute():
	if frappe.db.exists("Process Task", PROCESS_TASK):
		frappe.db.set_value("Process Task", PROCESS_TASK, "is_active", 0, update_modified=False)

	if frappe.db.exists("Scheduled Job Type", SCHEDULED_JOB_TYPE):
		frappe.delete_doc("Scheduled Job Type", SCHEDULED_JOB_TYPE, ignore_permissions=True, force=True, delete_permanently=True)
