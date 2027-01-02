"""Mobile endpoints for Shift Permission.

The form follows the desk Shift Permission: the same fields, and the same rules, which
live in the Shift Permission Lifecycle process and are not repeated here. The employee is always
the logged-in user's own record, never one passed in by the app.

The earlier endpoints in this module could not work against the current DocType (they
wrote a permission_type field that no longer exists, and waited for a "Pending" state the
workflow never sets), so they were replaced rather than kept beside these.
"""

import frappe
from frappe import _
from frappe.utils import add_months, get_datetime, getdate, today

from one_fm.api.v1.resignation import complete_waiting_task, get_waiting_task
from one_fm.api.v1.utils import response, validate_time
from one_fm.operations.doctype.shift_permission.shift_permission import fetch_approver

DOCTYPE = "Shift Permission"
PENDING = "Pending Approver"
SUBMIT_ACTION = "Submit for Review"
APPROVE_ACTION = "Approve"
REJECT_ACTION = "Reject"
LOG_TYPES = ("IN", "OUT")
VIEWS = ("mine", "to_approve")
# Allowed values of the list's status filter.
STATUSES = (PENDING, "Approved", "Rejected", "Cancelled")
# With no dates, the list covers this many months back, as the Leave list does.
DEFAULT_LIST_MONTHS = 2
# Errors are returned as a response instead of raised, so Frappe would commit
# whatever a failed write left behind. Writes run inside this savepoint instead.
SAVEPOINT = "shift_permission_api"

LIST_FIELDS = [
	"name",
	"employee",
	"emp_name",
	"date",
	"log_type",
	"arrival_time",
	"leaving_time",
	"workflow_state",
	"approver_name",
]
DETAIL_FIELDS = LIST_FIELDS + [
	"reason",
	"shift",
	"shift_type",
	"roster_type",
	"assigned_shift",
	"shift_supervisor",
	"docstatus",
]


def _error(error: Exception) -> dict:
	frappe.clear_messages()
	if isinstance(error, frappe.PermissionError):
		return response("Forbidden", 403, None, str(error) or _("Not permitted."))
	if isinstance(error, frappe.DoesNotExistError):
		return response("Resource Not Found", 404, None, str(error))
	if isinstance(error, frappe.ValidationError):
		return response("Bad Request", 400, None, str(error))
	frappe.log_error(title="Shift Permission API", message=frappe.get_traceback())
	return response("Internal Server Error", 500, None, _("Something went wrong. Please try again."))


def _undo_failed_write() -> None:
	"""Roll back to SAVEPOINT after a failed write, so the caller's original error is the
	one reported.

	The savepoint can be gone by then: an approval may add an Employee Checkin, whose
	after_insert commits, and a deadlock rolls the whole transaction back. Either releases the savepoint, and
	rolling back to it then fails with "SAVEPOINT does not exist" (MariaDB 1305), hiding the
	real error. In that case roll back what is left of the transaction instead; whatever was
	committed before the failure cannot be undone from here either way."""
	try:
		frappe.db.rollback(save_point=SAVEPOINT)
	except Exception:
		frappe.db.rollback()


def _session_employee() -> frappe._dict:
	employee = frappe.db.get_value(
		"Employee",
		{"user_id": frappe.session.user},
		["name", "employee_id", "employee_name"],
		as_dict=True,
	)
	if not employee:
		frappe.throw(_("No employee record is linked to your user."), frappe.PermissionError)
	return employee


def _shift_details(employee: str, date: str) -> frappe._dict:
	"""The employee's shift on the date and its approver, as the desk form fetches them."""
	try:
		details = fetch_approver(employee, date) or {}
	except frappe.ValidationError:
		details = {}
	if not details.get("shift_assignment"):
		frappe.throw(_("No shift found for the selected date"), frappe.DoesNotExistError)
	if not details.get("approver"):
		frappe.throw(_("No approver found for your shift on the selected date"), frappe.DoesNotExistError)
	return frappe._dict(details)


def _get_request(name: str, employee: frappe._dict):
	"""The request, if the user may see it: its employee, its approver, or anyone the
	desk lets read it."""
	if not name or not frappe.db.exists(DOCTYPE, name):
		frappe.throw(_("Shift Permission {0} not found.").format(name), frappe.DoesNotExistError)
	doc = frappe.get_doc(DOCTYPE, name)
	if employee.name not in (doc.employee, doc.shift_supervisor) and not doc.has_permission("read"):
		frappe.throw(_("You are not allowed to view this Shift Permission."), frappe.PermissionError)
	return doc


def _is_approver(doc, employee: frappe._dict) -> bool:
	return doc.shift_supervisor == employee.name


def _can_act(doc, employee: frappe._dict) -> bool:
	"""True when this user is the approver and the desk would show them the Approve action."""
	if doc.workflow_state != PENDING or not _is_approver(doc, employee):
		return False
	return get_waiting_task(DOCTYPE, doc.name, APPROVE_ACTION) is not None


def _take_action(doc, action: str) -> None:
	"""Complete the process task waiting on the request with the session user's action."""
	task = get_waiting_task(DOCTYPE, doc.name, action)
	if not task:
		frappe.throw(_("You cannot {0} Shift Permission {1} now.").format(_(action), doc.name), frappe.PermissionError)
	complete_waiting_task(task, action)
	doc.reload()


@frappe.whitelist(methods=["GET"])
def get_form_defaults() -> dict:
	"""Read-only employee details for the form: the desk's Employee and Employee Name."""
	try:
		employee = _session_employee()
		return response(
			"Success",
			200,
			{
				"employee": employee.name,
				"employee_id": employee.employee_id,
				"employee_name": employee.employee_name,
				"log_types": list(LOG_TYPES),
				"date": today(),
			},
		)
	except Exception as error:
		return _error(error)


@frappe.whitelist(methods=["GET"])
def get_shift_details(date: str) -> dict:
	"""The shift fields the desk form fetches once a date is picked. 404 when there is no shift."""
	try:
		employee = _session_employee()
		details = _shift_details(employee.name, date)
		return response(
			"Success",
			200,
			{
				"shift": details.shift,
				"shift_type": details.shift_type,
				"shift_assignment": details.shift_assignment,
				"roster_type": frappe.db.get_value("Shift Assignment", details.shift_assignment, "roster_type"),
				"approver_name": frappe.db.get_value("Employee", details.approver, "employee_name"),
			},
		)
	except Exception as error:
		return _error(error)


@frappe.whitelist(methods=["POST"])
def create_shift_permission(
	date: str,
	log_type: str,
	reason: str,
	arrival_time: str | None = None,
	leaving_time: str | None = None,
) -> dict:
	"""Create the request and send it for approval in one step.

	The shift, its type and the approver are taken from the employee's Shift Assignment for
	the date, exactly as the desk form fetches them; the app cannot set them.
	"""
	try:
		employee = _session_employee()
		if log_type not in LOG_TYPES:
			frappe.throw(_("Log Type must be IN or OUT."))
		reason = (reason or "").strip()
		if not reason:
			frappe.throw(_("Reason is required."))
		# As on the desk: only the time that matches the log type is taken, and it is optional.
		time_value = (arrival_time if log_type == "IN" else leaving_time) or None
		if time_value and not validate_time(time_value):
			frappe.throw(_("Time must be in hh:mm:ss format."))

		details = _shift_details(employee.name, date)

		doc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"employee": employee.name,
				"date": date,
				"log_type": log_type,
				"reason": reason,
				"assigned_shift": details.shift_assignment,
				"shift": details.shift,
				"shift_type": details.shift_type,
				"shift_supervisor": details.approver,
			}
		)
		if time_value:
			# A missing time keeps the DocType default (Now), as on the desk form.
			doc.set("arrival_time" if log_type == "IN" else "leaving_time", time_value)
		frappe.db.savepoint(SAVEPOINT)
		try:
			doc.insert()
			_take_action(doc, SUBMIT_ACTION)
		except Exception:
			_undo_failed_write()
			raise
		return response(
			"Success",
			201,
			{
				"name": doc.name,
				"workflow_state": doc.workflow_state,
				"approver_name": doc.approver_name,
				"message": _("Your Shift Permission has been submitted"),
			},
		)
	except Exception as error:
		return _error(error)


def _posted_between(from_date: str | None, to_date: str | None) -> list:
	"""Creation filter for the list. Like the Leave list, it filters on the date the
	request was posted, and defaults to the last DEFAULT_LIST_MONTHS months."""
	if from_date and to_date:
		start, end = getdate(from_date), getdate(to_date)
		if start > end:
			frappe.throw(_("From Date cannot be after To Date."))
	else:
		end = getdate(today())
		start = add_months(end, -DEFAULT_LIST_MONTHS)
	return ["between", [get_datetime(f"{start} 00:00:00"), get_datetime(f"{end} 23:59:59.999999")]]


@frappe.whitelist(methods=["GET"])
def list_shift_permissions(
	view: str = "mine",
	from_date: str | None = None,
	to_date: str | None = None,
	log_type: str | None = None,
	status: str | None = None,
) -> dict:
	"""mine: the user's own requests. to_approve: requests waiting on the user.

	Both are limited to requests posted between from_date and to_date, and can be
	narrowed by log type. status narrows mine only: to_approve is always pending.
	"""
	try:
		employee = _session_employee()
		if view not in VIEWS:
			frappe.throw(_("View must be one of: {0}").format(", ".join(VIEWS)))
		if log_type and log_type not in LOG_TYPES:
			frappe.throw(_("Log Type must be one of: {0}").format(", ".join(LOG_TYPES)))
		if status and status not in STATUSES:
			frappe.throw(_("Status must be one of: {0}").format(", ".join(STATUSES)))

		filters = {"creation": _posted_between(from_date, to_date)}
		if log_type:
			filters["log_type"] = log_type
		# Every request in the range, as the Leave list returns them; the range bounds the size.
		args = {"fields": LIST_FIELDS, "order_by": "creation desc", "limit_page_length": 0}

		if view == "mine":
			filters["employee"] = employee.name
			if status:
				filters["workflow_state"] = status
			requests = frappe.get_list(DOCTYPE, filters=filters, **args)
		else:
			# get_all, because the approver filter is itself the access rule: the list
			# holds only requests that name this user's employee as approver. get_list
			# would apply the approver's Employee user permission and hide the requests
			# of the people they approve for, which the desk still lets them approve.
			filters.update({"shift_supervisor": employee.name, "workflow_state": PENDING, "docstatus": 0})
			requests = frappe.get_all(DOCTYPE, filters=filters, **args)
		return response("Success", 200, requests)
	except Exception as error:
		return _error(error)


@frappe.whitelist(methods=["GET"])
def get_shift_permission(name: str) -> dict:
	try:
		employee = _session_employee()
		doc = _get_request(name, employee)
		data = {field: doc.get(field) for field in DETAIL_FIELDS}
		data["employee_id"] = frappe.db.get_value("Employee", doc.employee, "employee_id")
		data["can_approve"] = _can_act(doc, employee)
		return response("Success", 200, data)
	except Exception as error:
		return _error(error)


def _act(name: str, action: str) -> dict:
	employee = _session_employee()
	doc = _get_request(name, employee)
	if doc.workflow_state != PENDING:
		frappe.throw(_("This Shift Permission is {0}, not {1}.").format(_(doc.workflow_state), _(PENDING)))
	if not _is_approver(doc, employee):
		frappe.throw(_("Only the approver can act on this Shift Permission."), frappe.PermissionError)
	# The process task checks that the user may act, and runs the same steps as the desk buttons.
	frappe.db.savepoint(SAVEPOINT)
	try:
		_take_action(doc, action)
	except Exception:
		_undo_failed_write()
		raise
	return response("Success", 200, {"name": doc.name, "workflow_state": doc.workflow_state})


@frappe.whitelist(methods=["POST"])
def approve_shift_permission(name: str) -> dict:
	try:
		return _act(name, APPROVE_ACTION)
	except Exception as error:
		return _error(error)


@frappe.whitelist(methods=["POST"])
def reject_shift_permission(name: str) -> dict:
	try:
		return _act(name, REJECT_ACTION)
	except Exception as error:
		return _error(error)
