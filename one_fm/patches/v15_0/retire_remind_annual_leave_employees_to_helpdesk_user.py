import frappe

# WI-004996: the 08:00 "leave ending in 6 days" reminder now runs as the Processa timer
# process annual_leave_resumption_lifecycle_bec2b521. Retire the old Process Task and
# the Scheduled Job Type that pointed at the deleted function.
PROCESS_TASK = "P-TASK-2026-00012"
SCHEDULED_JOB_TYPE = "leave_application.remind_annual_leave_employees_to_helpdesk_user"


def execute():
	if frappe.db.exists("Process Task", PROCESS_TASK):
		frappe.db.set_value("Process Task", PROCESS_TASK, "is_active", 0)

	if frappe.db.exists("Scheduled Job Type", SCHEDULED_JOB_TYPE):
		frappe.delete_doc(
			"Scheduled Job Type", SCHEDULED_JOB_TYPE, ignore_permissions=True, delete_permanently=1
		)
