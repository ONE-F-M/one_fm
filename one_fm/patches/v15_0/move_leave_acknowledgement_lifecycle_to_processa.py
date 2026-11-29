import frappe

from one_fm.grd.processa import retire_workflow


def execute():
	retire_workflow(
		"Leave Acknowledgement Form",
		"Leave Acknowledgement Form",
		("Leave Acknowledgement Form - Pending Confirmation", "Leave Acknowledgement Form - Pending HR"),
	)

	# The map assigns its own tasks. The ToDos the old assignment rules opened are closed off;
	# the forms themselves, open or Approved, are not touched.
	for name in frappe.get_all(
		"ToDo",
		filters={"reference_type": "Leave Acknowledgement Form", "status": "Open"},
		pluck="name",
	):
		frappe.db.set_value("ToDo", name, "status", "Cancelled")
