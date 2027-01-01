"""Retire the Process Task and the job type that still point at the removed manage_helpdesk_leave_assignments.

The HelpDesk assignment runs as the Processa timer process update_helpdesk_assignment_d1b25947.
"""

import frappe

METHOD_SUFFIX = ".manage_helpdesk_leave_assignments"


def execute():
	method_filter = ["like", f"%{METHOD_SUFFIX}"]

	for name in frappe.get_all(
		"Process Task", filters={"method": method_filter, "is_active": 1}, pluck="name"
	):
		frappe.db.set_value("Process Task", name, "is_active", 0)

	for name in frappe.get_all("Scheduled Job Type", filters={"method": method_filter}, pluck="name"):
		frappe.delete_doc("Scheduled Job Type", name, ignore_permissions=True, delete_permanently=1)
