import frappe

# The Initiate Start Leave timer maps now run the 23:45 Leave Handover transfer. Switch off its
# Process Task and delete its Scheduled Job Type, which deactivating the task does not remove.
PROCESS_TASK = "P-TASK-2025-00017"
SCHEDULED_JOB_TYPE = "leave_handover.reliever_assignment_on_leave_start"


def execute():
	if frappe.db.exists("Process Task", PROCESS_TASK):
		frappe.db.set_value("Process Task", PROCESS_TASK, "is_active", 0, update_modified=False)

	if frappe.db.exists("Scheduled Job Type", SCHEDULED_JOB_TYPE):
		frappe.delete_doc(
			"Scheduled Job Type", SCHEDULED_JOB_TYPE, ignore_permissions=True, force=True, delete_permanently=True
		)
