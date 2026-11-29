import frappe

from one_fm.grd.processa import retire_workflow


def execute():
	retire_workflow(
		"Leave Acknowledgement Form",
		"Leave Acknowledgement Form",
		("Leave Acknowledgement Form - Pending Confirmation", "Leave Acknowledgement Form - Pending HR"),
	)

	# The map assigns its own tasks. Open ToDos from the old rules are cancelled; the forms are not touched.
	frappe.db.set_value(
		"ToDo",
		{"reference_type": "Leave Acknowledgement Form", "status": "Open"},
		"status",
		"Cancelled",
	)
