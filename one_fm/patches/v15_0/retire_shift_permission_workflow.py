import frappe

from one_fm.grd.processa import retire_workflow

DOCTYPE = "Shift Permission"
RULE = "Shift Permission Approver"


def execute():
	"""Hand Shift Permission to its Processa map.

	Switches off the Workflow and its Assignment Rule and closes the open ToDos the rule made.
	Safe to rerun.
	"""
	retire_workflow(DOCTYPE, DOCTYPE, [RULE])
	frappe.db.set_value(
		"ToDo",
		{"reference_type": DOCTYPE, "assignment_rule": RULE, "status": "Open"},
		"status",
		"Closed",
	)
