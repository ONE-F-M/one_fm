import frappe

from one_fm.grd.processa import retire_workflow

MODEL = "Work Contract Lifecycle - v1"
DOCTYPE = "Work Contract"
CLOSED_STATES = ("Completed", "Cancelled", "Applicant not Signed")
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
	if frappe.db.exists("Notification", "Work Contract"):
		frappe.db.set_value("Notification", "Work Contract", "enabled", 0)
	if frappe.db.get_value("BPMN Process Model", MODEL, "is_active"):
		backfill()
	else:
		print(f"{MODEL} is not active. Import it, then run: bench execute {__name__}.backfill")


def backfill():
	"""Start the map for each open contract whose onboarding is still open. Safe to rerun."""
	from processa.processa_engine.instances.starting import start_process

	contract = frappe.qb.DocType(DOCTYPE)
	onboarding = frappe.qb.DocType("Onboard Employee")
	names = (
		frappe.qb.from_(contract)
		.join(onboarding)
		.on(onboarding.name == contract.onboard_employee)
		.select(contract.name)
		.where(contract.workflow_state.notin(CLOSED_STATES))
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
			frappe.log_error(title=f"Work Contract backfill failed for {name}", message=frappe.get_traceback())
