"""Mobile endpoints for Attendance Request.

The form follows the desk Attendance Request: the same fields, and the same rules,
which live in the Attendance Request Lifecycle map and are not repeated here. The
employee is always the logged-in user's own record, never one passed in by the app.
"""

import frappe
from frappe import _
from frappe.utils import add_months, cint, get_datetime, getdate, today

from one_fm.api.v1.resignation import complete_waiting_task, get_waiting_task
from one_fm.api.v1.utils import response
from one_fm.utils import get_approver

DOCTYPE = "Attendance Request"
PENDING = "Pending Approval"
SUBMIT_ACTION = "Submit for Review"
APPROVE_ACTION = "Approve"
REJECT_ACTION = "Reject"
REASONS = ("Work From Home", "On Duty")
VIEWS = ("mine", "to_approve")
STATUSES = (PENDING, "Approved", "Rejected", "Cancelled")
# With no dates, the list covers this many months back, as the Leave list does.
DEFAULT_LIST_MONTHS = 2
# Errors are returned as a response instead of raised, so Frappe would commit
# whatever a failed write left behind. Writes run inside this savepoint instead.
SAVEPOINT = "attendance_request_api"

LIST_FIELDS = [
	"name",
	"employee",
	"employee_name",
	"reason",
	"from_date",
	"to_date",
	"half_day",
	"half_day_date",
	"workflow_state",
	"approver_name",
	"creation",
]
DETAIL_FIELDS = LIST_FIELDS + [
	"department",
	"company",
	"shift",
	"include_holidays",
	"explanation",
	"approver",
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
	frappe.log_error(title="Attendance Request API", message=frappe.get_traceback())
	return response("Internal Server Error", 500, None, _("Something went wrong. Please try again."))


def _session_employee() -> frappe._dict:
	employee = frappe.db.get_value(
		"Employee",
		{"user_id": frappe.session.user},
		["name", "employee_id", "employee_name", "department", "company", "shift_working"],
		as_dict=True,
	)
	if not employee:
		frappe.throw(_("No employee record is linked to your user."), frappe.PermissionError)
	return employee


def _get_request(name: str, employee: frappe._dict):
	"""The request, if the user may see it: its employee, its approver, or whoever
	the process lets decide on it."""
	if not name or not frappe.db.exists(DOCTYPE, name):
		frappe.throw(_("Attendance Request {0} not found.").format(name), frappe.DoesNotExistError)
	doc = frappe.get_doc(DOCTYPE, name)
	if (
		doc.employee != employee.name
		and doc.approver_user != frappe.session.user
		and not get_waiting_task(DOCTYPE, doc.name, APPROVE_ACTION)
	):
		frappe.throw(_("You are not allowed to view this Attendance Request."), frappe.PermissionError)
	return doc


def _can_act(doc) -> bool:
	"""True when the desk would show this user the Approve action on the request."""
	return bool(get_waiting_task(DOCTYPE, doc.name, APPROVE_ACTION))


def _undo() -> None:
	"""Roll back to the savepoint. A process that stops on an error commits, which removes the savepoint."""
	try:
		frappe.db.rollback(save_point=SAVEPOINT)
	except frappe.db.OperationalError:
		pass


@frappe.whitelist(methods=["GET"])
def get_form_defaults() -> dict:
	"""Read-only employee details for the form, and whether to show the Shift field."""
	try:
		employee = _session_employee()
		approver = get_approver(employee.name)
		approver_name = frappe.db.get_value("Employee", approver, "employee_name") if approver else None
		return response(
			"Success",
			200,
			{
				"employee": employee.name,
				"employee_id": employee.employee_id,
				"employee_name": employee.employee_name,
				"department": employee.department,
				"company": employee.company,
				"shift_working": cint(employee.shift_working),
				"approver_name": approver_name,
				"reasons": list(REASONS),
				"from_date": today(),
				"to_date": today(),
			},
		)
	except Exception as error:
		return _error(error)


@frappe.whitelist(methods=["GET"])
def get_shift_types() -> dict:
	"""Every Shift Type the user can read, as the desk Shift field offers."""
	try:
		_session_employee()
		shift_types = frappe.get_list("Shift Type", pluck="name", order_by="name asc")
		return response("Success", 200, shift_types)
	except Exception as error:
		return _error(error)


@frappe.whitelist(methods=["POST"])
def create_attendance_request(
	reason: str,
	from_date: str,
	to_date: str,
	explanation: str | None = None,
	shift: str | None = None,
	include_holidays: int = 0,
) -> dict:
	"""Create the request and send it for approval in one step.

	Half Day is not offered: the desk hides it and approval marks whole days only.
	"""
	try:
		employee = _session_employee()
		doc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"employee": employee.name,
				"reason": reason,
				"from_date": from_date,
				"to_date": to_date,
				"half_day": 0,
				# Only shift-working employees are offered the field.
				"shift": shift if cint(employee.shift_working) and shift else None,
				"include_holidays": cint(include_holidays),
				"explanation": (explanation or "").strip(),
			}
		)
		frappe.db.savepoint(SAVEPOINT)
		try:
			doc.insert()
			task = get_waiting_task(DOCTYPE, doc.name, SUBMIT_ACTION)
			if not task:
				frappe.throw(_("The Attendance Request could not be sent for approval. Please try again."))
			complete_waiting_task(task, SUBMIT_ACTION)
		except Exception:
			_undo()
			raise
		doc.reload()
		return response(
			"Success",
			201,
			{
				"name": doc.name,
				"workflow_state": doc.workflow_state,
				"approver_name": doc.approver_name,
				"message": _("Your Attendance Request has been submitted"),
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
def list_attendance_requests(
	view: str = "mine",
	from_date: str | None = None,
	to_date: str | None = None,
	reason: str | None = None,
	status: str | None = None,
) -> dict:
	"""mine: the user's own requests. to_approve: requests waiting on the user.

	Both are limited to requests posted between from_date and to_date, and can be
	narrowed by reason. status narrows mine only: to_approve is always pending.
	"""
	try:
		employee = _session_employee()
		if view not in VIEWS:
			frappe.throw(_("View must be one of: {0}").format(", ".join(VIEWS)))
		if reason and reason not in REASONS:
			frappe.throw(_("Reason must be one of: {0}").format(", ".join(REASONS)))
		if status and status not in STATUSES:
			frappe.throw(_("Status must be one of: {0}").format(", ".join(STATUSES)))

		filters = {"creation": _posted_between(from_date, to_date)}
		if reason:
			filters["reason"] = reason
		# Every request in the range, as the Leave list returns them; the range bounds the size.
		args = {"fields": LIST_FIELDS, "order_by": "creation desc", "limit_page_length": 0}

		if view == "mine":
			filters["employee"] = employee.name
			if status:
				filters["workflow_state"] = status
			requests = frappe.get_list(DOCTYPE, filters=filters, **args)
		else:
			# get_all, because the approver filter is itself the access rule: the
			# list holds only requests that name this user as approver. get_list
			# would hide a shift supervisor's requests that sit outside their
			# reports_to tree, which the desk still lets them approve.
			filters.update({"approver_user": frappe.session.user, "workflow_state": PENDING, "docstatus": 0})
			requests = frappe.get_all(DOCTYPE, filters=filters, **args)
		return response("Success", 200, requests)
	except Exception as error:
		return _error(error)


@frappe.whitelist(methods=["GET"])
def get_attendance_request(name: str) -> dict:
	try:
		employee = _session_employee()
		doc = _get_request(name, employee)
		data = {field: doc.get(field) for field in DETAIL_FIELDS}
		data["employee_id"] = frappe.db.get_value("Employee", doc.employee, "employee_id")
		data["can_approve"] = _can_act(doc)
		return response("Success", 200, data)
	except Exception as error:
		return _error(error)


def _act(name: str, action: str) -> dict:
	employee = _session_employee()
	doc = _get_request(name, employee)
	if doc.workflow_state != PENDING:
		frappe.throw(_("This Attendance Request is {0}, not {1}.").format(_(doc.workflow_state), _(PENDING)))
	task = get_waiting_task(DOCTYPE, doc.name, action)
	if not task:
		frappe.throw(_("Only the approver can act on this Attendance Request."), frappe.PermissionError)
	frappe.db.savepoint(SAVEPOINT)
	try:
		complete_waiting_task(task, action)
	except Exception:
		_undo()
		raise
	doc.reload()
	return response("Success", 200, {"name": doc.name, "workflow_state": doc.workflow_state})


@frappe.whitelist(methods=["POST"])
def approve_attendance_request(name: str) -> dict:
	try:
		return _act(name, APPROVE_ACTION)
	except Exception as error:
		return _error(error)


@frappe.whitelist(methods=["POST"])
def reject_attendance_request(name: str) -> dict:
	try:
		return _act(name, REJECT_ACTION)
	except Exception as error:
		return _error(error)
