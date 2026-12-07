import frappe

from one_fm.grd.processa import retire_workflow

DOCTYPE = "Project Manpower Request"
WORKFLOW = "Project Manpower Request"

# Two v1 Processa instances were left Active on PMRs the new process does not own.
# Instance name -> the PMR it was started for.
STALE_INSTANCES = {
	"neofaghe6o": "PR01282",
	"395m4cfnti": "PR01283",
}
REASON = "WI-004967: stale v1 instance retired when Project Manpower Request moved to its new Processa map"


def execute():
	"""Switch the Project Manpower Request Workflow off and cancel two stale Active instances.

	Only cancels; it never starts, replays or backfills a process instance. Safe to rerun and
	safe when the Workflow, the PMRs or the instances do not exist.
	"""
	retire_workflow(DOCTYPE, WORKFLOW, [])

	if not frappe.db.table_exists("BPMN Process Instance"):
		return

	for instance_name, docname in STALE_INSTANCES.items():
		instance_row = frappe.db.get_value(
			"BPMN Process Instance",
			instance_name,
			["status", "context_doctype", "context_docname"],
			as_dict=True,
		)
		if not instance_row:
			continue
		if (
			instance_row.status != "Active"
			or instance_row.context_doctype != DOCTYPE
			or instance_row.context_docname != docname
		):
			continue
		_cancel_instance(instance_name)


def _cancel_instance(instance_name):
	from processa.processa_engine.assignment import remove_frappe_assignment, split_users

	instance = frappe.get_doc("BPMN Process Instance", instance_name)
	for row in instance.active_tasks:
		if row.status != "Waiting":
			continue
		row.status = "Cancelled"
		for user in split_users(row.assigned_user or ""):
			remove_frappe_assignment(instance, user, status="Cancelled")
	instance.status = "Cancelled"
	instance.log_operator_action("Cancelled", REASON)
	instance.save(ignore_permissions=True)
