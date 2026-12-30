# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

"""Shift-supervisor notification sent as part of locking a stop, and the panel that lists them."""

import html
import json

import frappe
from frappe import _
from frappe.utils import cstr, getdate, now_datetime, today

from one_fm.operations.doctype.operations_shift.operations_shift import get_shift_supervisor

# Prefix that marks a manifest comment as a lock notice record.
LOCK_NOTICE_MARKER = "manifest-stop-lock:"


def stop_figures(stop_rows) -> dict:
	"""Present and absent head counts of the rows on the locked stop."""
	return {
		"present": sum(1 for row in stop_rows if row.attendance_status == "Present"),
		"absent": sum(1 for row in stop_rows if row.attendance_status == "Absent"),
	}


def split_recipients(stop_rows, supervisors) -> tuple:
	"""(recipients, projects with none) from the stop rows and {shift: supervisor} for shifts that have one."""
	recipients = {}
	missing = set()
	for row in stop_rows:
		supervisor = supervisors.get(row.operations_shift) if row.operations_shift else None
		if supervisor:
			recipients[supervisor["user"]] = supervisor
		else:
			missing.add(row.project or _("Unassigned"))
	return list(recipients.values()), sorted(missing)


def _shift_supervisors(shifts, date) -> dict:
	"""{Operations Shift: {employee, employee_name, user}} for shifts whose supervisor has a user."""
	supervisors = {}
	for shift, employee in shift_supervisor_ids(shifts, date).items():
		person = frappe.db.get_value("Employee", employee, ["employee_name", "user_id"], as_dict=True)
		if person and person.user_id:
			supervisors[shift] = {"employee": employee, "employee_name": person.employee_name, "user": person.user_id}
	return supervisors


def shift_supervisor_ids(shifts, date) -> dict:
	"""{Operations Shift: supervisor employee} from the supervisor table, else the supervisor field."""
	found = {
		shift: get_shift_supervisor(shift, date) or frappe.db.get_value("Operations Shift", shift, "supervisor")
		for shift in sorted(shifts)
	}
	return {shift: employee for shift, employee in found.items() if employee}


def _confirmation(stop_sequence, recipients, missing_projects) -> str:
	if not recipients:
		return _(
			"Stop {0} is locked. No supervisor is set on the shifts of this stop ({1}), so nothing could be sent."
		).format(stop_sequence, ", ".join(missing_projects))
	names = ", ".join(r["employee_name"] or r["employee"] for r in recipients)
	text = _("Stop {0} is locked. Notified: {1}.").format(stop_sequence, names)
	if missing_projects:
		text += " " + _("No supervisor is set for: {0}.").format(", ".join(missing_projects))
	return text


def send_lock_notification(doc, stop_rows, stop_sequence: int, trip_id) -> dict:
	"""Notify the shift supervisors of a stop's employees and record the attempt on the manifest.

	Runs inside the lock request, so a failure here rolls the lock back with it. Returns the
	notice record plus a ``confirmation`` sentence naming who was notified.
	"""
	frappe.has_permission("Transportation Manifest", "write", doc=doc, throw=True)
	first = stop_rows[0] if stop_rows else frappe._dict()
	accommodation = first.get("pickup_accommodation")
	figures = stop_figures(stop_rows)
	locked_at = now_datetime()
	trip_name = first.get("trip_name") or cstr(trip_id)
	stop_label = (
		(frappe.db.get_value("Accommodation", accommodation, "accommodation") if accommodation else None)
		or first.get("stop_name")
		or accommodation
		or cstr(stop_sequence)
	)

	supervisors = _shift_supervisors(
		{row.operations_shift for row in stop_rows if row.operations_shift}, doc.schedule_date
	)
	recipients, missing_projects = split_recipients(stop_rows, supervisors)

	subject = _("{0} stop {1} locked: {2} present, {3} absent").format(
		trip_name, stop_label, figures["present"], figures["absent"]
	)
	message = _(
		"Trip {0}, stop {1} ({2}) was locked at {3}. Present: {4}. Absent: {5}. Manifest: {6}."
	).format(
		trip_name, stop_sequence, stop_label, locked_at.strftime("%H:%M"),
		figures["present"], figures["absent"], doc.name,
	)
	for recipient in recipients:
		frappe.get_doc({
			"doctype": "Notification Log",
			"subject": subject,
			"email_content": message,
			"for_user": recipient["user"],
			"document_type": "Transportation Manifest",
			"document_name": doc.name,
			"from_user": frappe.session.user,
			"type": "Alert",
		}).insert(ignore_permissions=True)

	record = {
		"manifest": doc.name,
		"trip_id": cstr(trip_id),
		"trip_name": trip_name,
		"stop_sequence": stop_sequence,
		"stop_label": stop_label,
		"accommodation": accommodation,
		"present": figures["present"],
		"absent": figures["absent"],
		"locked_at": str(locked_at),
		"locked_by": frappe.session.user,
		"sent": bool(recipients),
		"recipients": recipients,
		"no_recipient_projects": missing_projects,
		"subject": subject,
		"message": message,
	}
	doc.add_comment("Info", LOCK_NOTICE_MARKER + json.dumps(record))
	return {**record, "confirmation": _confirmation(stop_sequence, recipients, missing_projects)}


@frappe.whitelist()
def get_lock_notifications(schedule_date: str | None = None, accommodation: str | None = None) -> list:
	"""Lock notices of one day, newest first, for the page's notification panel.

	Each item is the notice record (manifest, trip_name, stop_label, present, absent,
	locked_at, recipients, no_recipient_projects, sent, subject, message) plus ``logged_at``.
	"""
	frappe.has_permission("Transportation Manifest", "read", throw=True)
	manifests = frappe.get_list(
		"Transportation Manifest",
		filters={"schedule_date": getdate(schedule_date or today()), "docstatus": ["<", 2]},
		pluck="name",
	)
	if not manifests:
		return []

	# Manifest roles cannot read Comment; the manifest names above are already permission checked
	comments = frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": "Transportation Manifest",
			"reference_name": ["in", manifests],
			"comment_type": "Info",
			"content": ["like", LOCK_NOTICE_MARKER + "%"],
		},
		fields=["content", "creation"],
		order_by="creation desc",
	)
	notices = []
	for comment in comments:
		record = json.loads(html.unescape(comment.content)[len(LOCK_NOTICE_MARKER):])
		if accommodation and record.get("accommodation") != accommodation:
			continue
		record["logged_at"] = str(comment.creation)
		notices.append(record)
	return notices
