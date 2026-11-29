import frappe

# WI-004821: the Initiate End Leave process now runs in Processa, so the Python
# routines behind the old daily Process Task are gone. Switch the Process Task off
# and remove its Scheduled Job Type so the scheduler stops looking for the deleted
# one_fm.overrides.leave_application.update_employee_status_after_leave method.
PROCESS_TASK = "P-TASK-2026-00011"
SCHEDULED_JOB_TYPE = "leave_application.update_employee_status_after_leave"


def execute():
	if frappe.db.exists("Process Task", PROCESS_TASK):
		frappe.db.set_value("Process Task", PROCESS_TASK, "is_active", 0, update_modified=False)

	if frappe.db.exists("Scheduled Job Type", SCHEDULED_JOB_TYPE):
		frappe.delete_doc("Scheduled Job Type", SCHEDULED_JOB_TYPE, ignore_permissions=True, force=True, delete_permanently=True)
