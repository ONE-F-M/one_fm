import frappe

from one_fm.grd.processa import retire_workflow

DOCTYPE = "Employee Resignation Date Adjustment"

# Three production requests were still waiting on their supervisor when the Workflow went off.
# The Processa map does not assign a task for them, so their ToDos are closed here. The requests
# themselves are left as they are: HR will cancel them.
OPEN_REQUESTS = ("HR-ERE-202610-00003", "HR-ERE-202610-00007", "HR-ERE-202610-00008")


def execute():
	"""Hand Employee Resignation Date Adjustment to its Processa map.

	The map drives every state change and assigns every task, so the Workflow and every
	Assignment Rule on the doctype are switched off. Safe to rerun.
	"""
	rules = frappe.get_all("Assignment Rule", filters={"document_type": DOCTYPE}, pluck="name")
	retire_workflow(DOCTYPE, DOCTYPE, rules)

	frappe.db.set_value(
		"ToDo",
		{"reference_type": DOCTYPE, "reference_name": ["in", OPEN_REQUESTS], "status": "Open"},
		"status",
		"Closed",
	)
