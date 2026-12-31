"""
Approve the three Timesheets of 30 December 2026 left in Pending Approval by the move to Processa.

Why
	The Timesheet Lifecycle map replaced the Frappe Workflow at 20:36 on 30 December 2026. These
	timesheets reached Pending Approval earlier that day, under the old workflow, so they never got
	a Processa process. The 12:45 "Mark Timesheet Attendance" step approves only through a waiting
	"Review Timesheet" task, so it refused all three ("has no review step waiting in its Processa
	map") and then marked their employees Absent for 30 December.

What it does
	As Administrator, for each timesheet still a draft in Pending Approval:
	1. Starts the Timesheet Lifecycle process on it, as saving a new timesheet does.
	2. Takes "Submit" on "Submit Timesheet", which brings it back to Pending Approval with a
	   waiting "Review Timesheet" task.
	3. Takes "Approve" on "Review Timesheet". The map then submits the timesheet as Approved and
	   its "Mark Attendance From Timesheet" step turns the Absent attendance into Present.

	Each step runs the map's own checks. Administrator may act on a past timesheet there, so the
	patch works whatever day it runs. A timesheet that is no longer a draft in Pending Approval is
	left alone, and a process that already exists is reused, so a second run does nothing twice.
	Each timesheet is committed on its own. The outcome goes to the Error Log as
	"Timesheet approval patch: summary".

For a list of what would happen, without changing anything:
	bench execute one_fm.patches.v15_0.approve_pending_timesheets_before_processa_dec_2026.dry_run
"""

import frappe

MODEL = "Timesheet Lifecycle - v1"
SUBMIT_TASK = "Submit Timesheet"
REVIEW_TASK = "Review Timesheet"
SUMMARY_TITLE = "Timesheet approval patch: summary"
COMMENT = (
	"Approved by patch: this timesheet reached Pending Approval before the Timesheet Lifecycle "
	"map went live, so the daily approval could not reach it."
)

TIMESHEETS = [
	"TMS-2026-12-30-2006446",
	"TMS-2026-12-30-2006455",
	"TMS-2026-12-30-2006836",
]


def execute():
	if not frappe.db.exists(
		"Timesheet", {"name": ["in", TIMESHEETS], "docstatus": 0, "workflow_state": "Pending Approval"}
	):
		return

	previous_user = frappe.session.user
	frappe.set_user("Administrator")
	results = {}
	try:
		for name in TIMESHEETS:
			try:
				outcome = approve_one(name)
			except Exception:
				frappe.db.rollback()
				outcome = "failed: " + frappe.get_traceback().strip().splitlines()[-1][:200]
			results.setdefault(outcome, []).append(name)
			frappe.db.commit()
	finally:
		frappe.set_user(previous_user)
	log_summary(results)


def approve_one(name):
	"""Run one timesheet through its Processa process up to Approved and return what happened."""
	from one_fm.grd.processa import active_instance, complete_action
	from processa.api.instances import start_process

	if not frappe.db.exists("Timesheet", name):
		return "skipped: deleted"
	doc = frappe.get_doc("Timesheet", name)
	reason = skip_reason(doc)
	if reason:
		return "skipped: " + reason

	if not active_instance("Timesheet", name):
		start_process(
			MODEL,
			"Timesheet",
			name,
			frappe.as_json({"triggered_by": doc.owner, "trigger_doctype": "Timesheet", "trigger_docname": name}),
		)
		frappe.db.commit()

	if SUBMIT_TASK in waiting_tasks(name):
		complete_action(doc, "Submit", task_name=SUBMIT_TASK)
		frappe.db.commit()

	if not complete_action(doc, "Approve", task_name=REVIEW_TASK):
		return "failed: no waiting " + REVIEW_TASK + " task, process " + str(process_status(name))
	frappe.db.commit()

	doc.reload()
	if doc.docstatus != 1 or doc.workflow_state != "Approved":
		return "failed: not approved (" + str(doc.workflow_state) + "), process " + str(process_status(name))

	doc.add_comment("Comment", COMMENT)
	frappe.db.commit()
	if not attendance_is_present(doc):
		return "approved, but Attendance is not Present"
	return "approved"


def skip_reason(doc):
	"""Why this timesheet must not be touched, or None."""
	if doc.docstatus != 0 or doc.workflow_state != "Pending Approval":
		return "already " + str(doc.workflow_state)
	return None


def waiting_tasks(name):
	instance = frappe.db.get_value(
		"BPMN Process Instance",
		{"context_doctype": "Timesheet", "context_docname": name, "status": "Active"},
		"name",
	)
	if not instance:
		return []
	return [
		row.task_name
		for row in frappe.get_doc("BPMN Process Instance", instance).active_tasks
		if row.status == "Waiting"
	]


def process_status(name):
	return frappe.db.get_value(
		"BPMN Process Instance",
		{"context_doctype": "Timesheet", "context_docname": name},
		"status",
		order_by="creation desc",
	)


def attendance_is_present(doc):
	return bool(
		frappe.db.exists(
			"Attendance",
			{
				"employee": doc.employee,
				"attendance_date": doc.start_date,
				"docstatus": 1,
				"status": "Present",
			},
		)
	)


def log_summary(results):
	lines = []
	for outcome in sorted(results):
		names = results[outcome]
		lines.append(outcome + ": " + str(len(names)))
		lines.extend("\t" + name for name in names)
	frappe.log_error(title=SUMMARY_TITLE, message="\n".join(lines) or "nothing to do")
	frappe.db.commit()


def dry_run():
	"""Print what each timesheet would get, without changing anything."""
	for name in TIMESHEETS:
		if not frappe.db.exists("Timesheet", name):
			outcome = "skipped: deleted"
		else:
			reason = skip_reason(frappe.get_doc("Timesheet", name))
			outcome = ("skipped: " + reason) if reason else "would approve"
		print(name, outcome)
