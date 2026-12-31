"""
Approve as Present the Attendance Checks HR confirmed for 24 to 28 December 2026.

Why
	HR (the Attendance Manager) confirmed that these checks, still in Pending Approval, must be
	marked Present. The list's bulk Approve cannot fill Attendance Status, so the Processa step
	"Check Attendance Check" refuses every record, and only the Attendance Manager or
	Administrator may approve a check older than 48 hours.

What it does
	execute() only queues the first job, so migrate is not held up. Each job handles one check
	as Administrator, the same way approving it on the form does: it sets Attendance Status
	Present, Justification Other and REASON, completes the Processa task
	"Approve Attendance Check" (which marks the Attendance), checks the Attendance is now
	Present and repairs a half done approval. The job then queues the next check at the back of
	the queue, so other jobs keep running between two checks.

	A check is skipped, never forced, when it is no longer a draft in Pending Approval, has no
	Shift Assignment, is not a Basic shift, falls inside a submitted Leave Application or its
	Attendance is no longer Absent. Each record is committed on its own, so the run can stop and
	start again without doing anything twice. The outcome of every check goes to the Error Log
	as "Attendance Check approval patch: summary".

For a list of what would happen, without changing anything:
	bench execute one_fm.patches.v15_0.approve_hr_confirmed_attendance_checks_dec_2026.dry_run
To start the chain again from a given position after a worker restart:
	bench execute one_fm.patches.v15_0.approve_hr_confirmed_attendance_checks_dec_2026.start --kwargs "{'index': 0}"
"""

import frappe

REASON = "Confirmed present by HR (Attendance Manager) on HD 2007122"
TASK_NAME = "Approve Attendance Check"
QUEUE = "default"
JOB_TIMEOUT = 900
JOB_METHOD = "one_fm.patches.v15_0.approve_hr_confirmed_attendance_checks_dec_2026.approve_next"
SUMMARY_TITLE = "Attendance Check approval patch: summary"

ATTENDANCE_CHECKS = [
	"HR-AC-HR-EMP-02881_2026-12-24_Basic",
	"HR-AC-HR-EMP-03561_2026-12-24_Basic",
	"HR-AC-HR-EMP-03620_2026-12-24_Basic",
	"HR-AC-HR-EMP-04100_2026-12-24_Basic",
	"HR-AC-HR-EMP-04179_2026-12-24_Basic",
	"HR-AC-HR-EMP-04214_2026-12-24_Basic",
	"HR-AC-HR-EMP-04399_2026-12-24_Basic",
	"HR-AC-HR-EMP-04418_2026-12-24_Basic",
	"HR-AC-HR-EMP-04454_2026-12-24_Basic",
	"HR-AC-HR-EMP-04624_2026-12-24_Basic",
	"HR-AC-HR-EMP-04635_2026-12-24_Basic",
	"HR-AC-HR-EMP-04652_2026-12-24_Basic",
	"HR-AC-HR-EMP-04656_2026-12-24_Basic",
	"HR-AC-HR-EMP-04661_2026-12-24_Basic",
	"HR-AC-HR-EMP-04665_2026-12-24_Basic",
	"HR-AC-HR-EMP-04678_2026-12-24_Basic",
	"HR-AC-HR-EMP-04679_2026-12-24_Basic",
	"HR-AC-HR-EMP-04691_2026-12-24_Basic",
	"HR-AC-HR-EMP-04712_2026-12-24_Basic",
	"HR-AC-HR-EMP-04715_2026-12-24_Basic",
	"HR-AC-HR-EMP-04723_2026-12-24_Basic",
	"HR-AC-HR-EMP-04726_2026-12-24_Basic",
	"HR-AC-HR-EMP-04727_2026-12-24_Basic",
	"HR-AC-HR-EMP-04728_2026-12-24_Basic",
	"HR-AC-HR-EMP-04729_2026-12-24_Basic",
	"HR-AC-HR-EMP-04731_2026-12-24_Basic",
	"HR-AC-HR-EMP-04746_2026-12-24_Basic",
	"HR-AC-HR-EMP-04755_2026-12-24_Basic",
	"HR-AC-HR-EMP-00534_2026-12-25_Basic",
	"HR-AC-HR-EMP-02615_2026-12-25_Basic",
	"HR-AC-HR-EMP-02633_2026-12-25_Basic",
	"HR-AC-HR-EMP-03191_2026-12-25_Basic",
	"HR-AC-HR-EMP-03214_2026-12-25_Basic",
	"HR-AC-HR-EMP-03266_2026-12-25_Basic",
	"HR-AC-HR-EMP-03561_2026-12-25_Basic",
	"HR-AC-HR-EMP-03684_2026-12-25_Basic",
	"HR-AC-HR-EMP-03699_2026-12-25_Basic",
	"HR-AC-HR-EMP-04214_2026-12-25_Basic",
	"HR-AC-HR-EMP-04454_2026-12-25_Basic",
	"HR-AC-HR-EMP-04581_2026-12-25_Basic",
	"HR-AC-HR-EMP-04624_2026-12-25_Basic",
	"HR-AC-HR-EMP-04635_2026-12-25_Basic",
	"HR-AC-HR-EMP-04656_2026-12-25_Basic",
	"HR-AC-HR-EMP-04661_2026-12-25_Basic",
	"HR-AC-HR-EMP-04665_2026-12-25_Basic",
	"HR-AC-HR-EMP-04712_2026-12-25_Basic",
	"HR-AC-HR-EMP-04715_2026-12-25_Basic",
	"HR-AC-HR-EMP-04723_2026-12-25_Basic",
	"HR-AC-HR-EMP-04726_2026-12-25_Basic",
	"HR-AC-HR-EMP-04727_2026-12-25_Basic",
	"HR-AC-HR-EMP-04728_2026-12-25_Basic",
	"HR-AC-HR-EMP-04729_2026-12-25_Basic",
	"HR-AC-HR-EMP-04731_2026-12-25_Basic",
	"HR-AC-HR-EMP-04755_2026-12-25_Basic",
	"HR-AC-HR-EMP-00044_2026-12-26_Basic",
	"HR-AC-HR-EMP-00810_2026-12-26_Basic",
	"HR-AC-HR-EMP-03165_2026-12-26_Basic",
	"HR-AC-HR-EMP-03698_2026-12-26_Basic",
	"HR-AC-HR-EMP-04048_2026-12-26_Basic",
	"HR-AC-HR-EMP-04214_2026-12-26_Basic",
	"HR-AC-HR-EMP-04399_2026-12-26_Basic",
	"HR-AC-HR-EMP-04400_2026-12-26_Basic",
	"HR-AC-HR-EMP-04454_2026-12-26_Basic",
	"HR-AC-HR-EMP-04624_2026-12-26_Basic",
	"HR-AC-HR-EMP-04635_2026-12-26_Basic",
	"HR-AC-HR-EMP-04652_2026-12-26_Basic",
	"HR-AC-HR-EMP-04656_2026-12-26_Basic",
	"HR-AC-HR-EMP-04661_2026-12-26_Basic",
	"HR-AC-HR-EMP-04663_2026-12-26_Basic",
	"HR-AC-HR-EMP-04665_2026-12-26_Basic",
	"HR-AC-HR-EMP-04712_2026-12-26_Basic",
	"HR-AC-HR-EMP-04715_2026-12-26_Basic",
	"HR-AC-HR-EMP-04723_2026-12-26_Basic",
	"HR-AC-HR-EMP-04726_2026-12-26_Basic",
	"HR-AC-HR-EMP-04727_2026-12-26_Basic",
	"HR-AC-HR-EMP-04728_2026-12-26_Basic",
	"HR-AC-HR-EMP-04729_2026-12-26_Basic",
	"HR-AC-HR-EMP-04731_2026-12-26_Basic",
	"HR-AC-HR-EMP-04755_2026-12-26_Basic",
	"HR-AC-HR-EMP-00044_2026-12-27_Basic",
	"HR-AC-HR-EMP-00810_2026-12-27_Basic",
	"HR-AC-HR-EMP-02607_2026-12-27_Basic",
	"HR-AC-HR-EMP-02644_2026-12-27_Basic",
	"HR-AC-HR-EMP-02962_2026-12-27_Basic",
	"HR-AC-HR-EMP-03165_2026-12-27_Basic",
	"HR-AC-HR-EMP-03561_2026-12-27_Basic",
	"HR-AC-HR-EMP-03604_2026-12-27_Basic",
	"HR-AC-HR-EMP-03911_2026-12-27_Basic",
	"HR-AC-HR-EMP-04067_2026-12-27_Basic",
	"HR-AC-HR-EMP-04214_2026-12-27_Basic",
	"HR-AC-HR-EMP-04350_2026-12-27_Basic",
	"HR-AC-HR-EMP-04454_2026-12-27_Basic",
	"HR-AC-HR-EMP-04581_2026-12-27_Basic",
	"HR-AC-HR-EMP-04616_2026-12-27_Basic",
	"HR-AC-HR-EMP-04624_2026-12-27_Basic",
	"HR-AC-HR-EMP-04635_2026-12-27_Basic",
	"HR-AC-HR-EMP-04639_2026-12-27_Basic",
	"HR-AC-HR-EMP-04652_2026-12-27_Basic",
	"HR-AC-HR-EMP-04656_2026-12-27_Basic",
	"HR-AC-HR-EMP-04661_2026-12-27_Basic",
	"HR-AC-HR-EMP-04663_2026-12-27_Basic",
	"HR-AC-HR-EMP-04665_2026-12-27_Basic",
	"HR-AC-HR-EMP-04712_2026-12-27_Basic",
	"HR-AC-HR-EMP-04715_2026-12-27_Basic",
	"HR-AC-HR-EMP-04723_2026-12-27_Basic",
	"HR-AC-HR-EMP-04726_2026-12-27_Basic",
	"HR-AC-HR-EMP-04727_2026-12-27_Basic",
	"HR-AC-HR-EMP-04728_2026-12-27_Basic",
	"HR-AC-HR-EMP-04729_2026-12-27_Basic",
	"HR-AC-HR-EMP-04731_2026-12-27_Basic",
	"HR-AC-HR-EMP-04744_2026-12-27_Basic",
	"HR-AC-HR-EMP-04746_2026-12-27_Basic",
	"HR-AC-HR-EMP-00044_2026-12-28_Basic",
	"HR-AC-HR-EMP-00810_2026-12-28_Basic",
	"HR-AC-HR-EMP-02644_2026-12-28_Basic",
	"HR-AC-HR-EMP-02962_2026-12-28_Basic",
	"HR-AC-HR-EMP-03561_2026-12-28_Basic",
	"HR-AC-HR-EMP-04039_2026-12-28_Basic",
	"HR-AC-HR-EMP-04214_2026-12-28_Basic",
	"HR-AC-HR-EMP-04284_2026-12-28_Basic",
	"HR-AC-HR-EMP-04399_2026-12-28_Basic",
	"HR-AC-HR-EMP-04413_2026-12-28_Basic",
	"HR-AC-HR-EMP-04454_2026-12-28_Basic",
	"HR-AC-HR-EMP-04624_2026-12-28_Basic",
	"HR-AC-HR-EMP-04652_2026-12-28_Basic",
	"HR-AC-HR-EMP-04656_2026-12-28_Basic",
	"HR-AC-HR-EMP-04661_2026-12-28_Basic",
	"HR-AC-HR-EMP-04663_2026-12-28_Basic",
	"HR-AC-HR-EMP-04665_2026-12-28_Basic",
	"HR-AC-HR-EMP-04715_2026-12-28_Basic",
	"HR-AC-HR-EMP-04727_2026-12-28_Basic",
	"HR-AC-HR-EMP-04728_2026-12-28_Basic",
	"HR-AC-HR-EMP-04729_2026-12-28_Basic",
	"HR-AC-HR-EMP-04731_2026-12-28_Basic",
	"HR-AC-HR-EMP-04746_2026-12-28_Basic",
	"HR-AC-HR-EMP-04755_2026-12-28_Basic",
	"HR-AC-HR-EMP-04761_2026-12-28_Basic",
]


def execute():
	if not frappe.db.exists("Attendance Check", {"name": ["in", ATTENDANCE_CHECKS], "docstatus": 0}):
		return
	start()


def start(index=0):
	enqueue_next(int(index), {})


def enqueue_next(index, results):
	"""Queue the job for the check at `index`. Never raises, so migrate and the chain are never broken by it."""
	try:
		# With the queue Redis down, frappe.enqueue runs the job inline during migrate, which would
		# approve every check inside the deploy. Stop instead and say where to start again.
		from frappe.utils.background_jobs import get_redis_conn

		get_redis_conn().ping()
		frappe.enqueue(
			JOB_METHOD,
			queue=QUEUE,
			timeout=JOB_TIMEOUT,
			enqueue_after_commit=True,
			index=index,
			results=results,
		)
	except Exception:
		frappe.log_error(
			title=SUMMARY_TITLE,
			message="Could not queue the check at index " + str(index) + ", start again from it with start(index="
			+ str(index) + ").\nDone so far: " + frappe.as_json(results) + "\n\n" + frappe.get_traceback(),
		)


def approve_next(index=0, results=None):
	"""Approve the check at `index`, record what happened and queue the next one."""
	results = results or {}
	if index >= len(ATTENDANCE_CHECKS):
		log_summary(results)
		return

	name = ATTENDANCE_CHECKS[index]
	try:
		outcome = approve_one(name)
	except Exception:
		frappe.db.rollback()
		outcome = "failed: " + frappe.get_traceback().strip().splitlines()[-1][:200]

	results.setdefault(outcome, []).append(name)
	frappe.db.commit()
	enqueue_next(index + 1, results)


def approve_one(name):
	"""Approve one check as Present and return what happened to it."""
	from one_fm.grd.processa import complete_action

	if not frappe.db.exists("Attendance Check", name):
		return "skipped: deleted"
	doc = frappe.get_doc("Attendance Check", name)
	if doc.docstatus != 0 or doc.workflow_state != "Pending Approval":
		return "skipped: already " + str(doc.workflow_state)
	reason = skip_reason(doc)
	if reason:
		return "skipped: " + reason

	doc.db_set(
		{"attendance_status": "Present", "justification": "Other", "other_reason": REASON},
		update_modified=False,
	)
	if not complete_action(doc, "Approve", task_name=TASK_NAME):
		frappe.db.rollback()
		return "failed: no waiting Approve task"

	doc.reload()
	if doc.docstatus != 1:
		frappe.db.rollback()
		# An engine fault is committed by Processa itself and leaves the process Errored, not Active.
		status = frappe.db.get_value(
			"BPMN Process Instance",
			{"context_doctype": doc.doctype, "context_docname": doc.name},
			"status",
			order_by="creation desc",
		)
		return "failed: not submitted, process " + str(status)
	frappe.db.commit()

	outcome = "approved"
	if not attendance_is_present(doc):
		doc.update_employee_checkin_records()
		doc.mark_attendance()
		frappe.db.commit()
		if not attendance_is_present(doc):
			return "failed: approved but Attendance is not Present"
		outcome = "approved and Attendance repaired"

	doc.add_comment("Comment", "Approved as Present by patch: " + REASON + ".")
	frappe.db.commit()
	return outcome


def skip_reason(doc):
	"""Why this check must not be approved, or None."""
	if not doc.shift_assignment:
		return "no Shift Assignment"
	if doc.roster_type != "Basic":
		return "roster type " + str(doc.roster_type)
	leave = frappe.db.get_value(
		"Leave Application",
		{
			"employee": doc.employee,
			"from_date": ["<=", doc.date],
			"to_date": [">=", doc.date],
			"docstatus": 1,
		},
		"name",
	)
	if leave:
		return "on leave " + leave
	statuses = frappe.get_all(
		"Attendance",
		filters={
			"employee": doc.employee,
			"attendance_date": doc.date,
			"roster_type": doc.roster_type,
			"docstatus": ["<", 2],
		},
		pluck="status",
	)
	other = [status for status in statuses if status != "Absent"]
	if other:
		return "Attendance already " + other[0]
	return None


def attendance_is_present(doc):
	return bool(
		frappe.db.exists(
			"Attendance",
			{
				"employee": doc.employee,
				"attendance_date": doc.date,
				"roster_type": doc.roster_type,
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
	"""Print what each check would get, without changing anything."""
	counts = {}
	for name in ATTENDANCE_CHECKS:
		if not frappe.db.exists("Attendance Check", name):
			outcome = "skipped: deleted"
		else:
			doc = frappe.get_doc("Attendance Check", name)
			if doc.docstatus != 0 or doc.workflow_state != "Pending Approval":
				outcome = "skipped: already " + str(doc.workflow_state)
			else:
				reason = skip_reason(doc)
				outcome = ("skipped: " + reason) if reason else "would approve"
		counts[outcome] = counts.get(outcome, 0) + 1
		print(name, outcome)
	print(counts)
