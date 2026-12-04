import frappe

from one_fm.grd.processa import retire_workflow

MODEL = "Duty Commencement Lifecycle - v1"
DOCTYPE = "Duty Commencement"
OPEN_STATES = ("Open", "Submitted for Applicant Review")
OPEN_ONBOARDING_STATES = (
	"Open",
	"Inform Applicant",
	"Applicant Attended",
	"Work Contract",
	"Duty Commencement",
	"Bank Account",
	"Mobile App Enrolment",
)


def execute():
	retire_workflow(DOCTYPE, DOCTYPE, ())
	# Inactive since 2021 and not in the repo.
	if frappe.db.exists("Workflow", "Duty Commencement 1"):
		frappe.delete_doc("Workflow", "Duty Commencement 1", ignore_permissions=True)
	if frappe.db.get_value("BPMN Process Model", MODEL, "is_active"):
		backfill()
	else:
		print(f"{MODEL} is not active. Import it, then run: bench execute {__name__}.backfill")


def backfill():
	"""Start the map for each open Duty Commencement whose onboarding is still open. Safe to rerun."""
	from processa.processa_engine.instances.starting import start_process

	duty = frappe.qb.DocType(DOCTYPE)
	onboarding = frappe.qb.DocType("Onboard Employee")
	names = (
		frappe.qb.from_(duty)
		.join(onboarding)
		.on(onboarding.name == duty.onboard_employee)
		.select(duty.name)
		.where(duty.workflow_state.isin(OPEN_STATES))
		.where(onboarding.workflow_state.isin(OPEN_ONBOARDING_STATES))
	).run(pluck=True)

	for name in names:
		if frappe.db.exists(
			"BPMN Process Instance",
			{"context_doctype": DOCTYPE, "context_docname": name, "status": ["!=", "Cancelled"]},
		):
			continue
		frappe.db.commit()  # processa commits when it halts an instance, so a savepoint does not survive  # nosemgrep
		try:
			start_process(MODEL, DOCTYPE, name)
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Duty Commencement backfill failed for {name}", message=frappe.get_traceback())
