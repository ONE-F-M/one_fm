import frappe

from one_fm.custom.workflow.workflow import create_workflow_action_master
from one_fm.grd.processa import retire_workflow

DOCTYPE = "Onboard Employee"
ACTIONS = ("Create Employee", "Create Employee ID", "Create ERPNext User")


def execute():
	create_workflow_action_master(list(ACTIONS))
	retire_workflow(DOCTYPE, DOCTYPE, ())
	# The creation ToDos from create_onboarding_from_job_offer; the map assigns its own tasks.
	frappe.db.set_value(
		"ToDo",
		{"reference_type": DOCTYPE, "status": "Open", "description": ["like", "%Employee Onboarding%"]},
		"status",
		"Closed",
	)
