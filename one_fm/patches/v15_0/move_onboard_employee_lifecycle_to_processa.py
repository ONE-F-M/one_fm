import frappe

from one_fm.custom.workflow.workflow import create_workflow_action_master
from one_fm.grd.processa import retire_workflow

DOCTYPE = "Onboard Employee"
MODEL = "Onboard Employee Lifecycle - v1"
ACTIONS = ("Create Employee", "Create Employee ID", "Create ERPNext User")
OPEN_STATES = (
	"Open",
	"Inform Applicant",
	"Applicant Attended",
	"Work Contract",
	"Duty Commencement",
	"Bank Account",
	"Mobile App Enrolment",
)
# Older open records are abandoned onboardings; only these join the map.
STARTED_SINCE = "2025-12-03"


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
	start_open_onboardings()


def start_open_onboardings():
	"""Start the map for each open onboarding with no live instance. Safe to rerun.

	Rerun after the map is imported: bench execute
	one_fm.patches.v15_0.move_onboard_employee_lifecycle_to_processa.start_open_onboardings
	"""
	if not frappe.db.get_value("BPMN Process Model", MODEL, "is_active"):
		print(f"{MODEL} is not active; open onboardings were not started.")
		return

	from processa.processa_engine.instances.starting import start_process

	names = frappe.get_all(
		DOCTYPE,
		filters={
			"workflow_state": ["in", OPEN_STATES],
			"docstatus": ["<", 2],
			"creation": [">=", STARTED_SINCE],
		},
		fields=["name", "job_offer"],
	)
	# A cancelled Job Offer link fails every save of the onboarding, so the map cannot move it.
	cancelled = set(
		frappe.get_all(
			"Job Offer",
			filters={"name": ["in", [d.job_offer for d in names if d.job_offer] or [""]], "docstatus": 2},
			pluck="name",
		)
	)
	started = 0
	for d in names:
		name = d.name
		if d.job_offer in cancelled:
			print(f"Skipped {name}: its Job Offer {d.job_offer} is cancelled.")
			continue
		if frappe.db.exists(
			"BPMN Process Instance",
			{"context_doctype": DOCTYPE, "context_docname": name, "status": ["!=", "Cancelled"]},
		):
			continue
		frappe.db.commit()  # processa commits when it halts an instance, so a savepoint does not survive  # nosemgrep
		try:
			start_process(MODEL, DOCTYPE, name)
			started += 1
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Onboard Employee start failed for {name}", message=frappe.get_traceback())
	print(f"Started {started} of {len(names)} open onboardings.")
