"""Mobile endpoints for Shift Permission.

The form follows the desk Shift Permission: the same fields, and the same rules, which
live in the ShiftPermission controller and are not repeated here. The employee is always
the logged-in user's own record, never one passed in by the app.

The earlier endpoints in this module could not work against the current DocType (they
wrote a permission_type field that no longer exists, and waited for a "Pending" state the
workflow never sets), so they were replaced rather than kept beside these.
"""

import frappe
from frappe import _
from frappe.model.workflow import apply_workflow, get_transitions
from frappe.utils import cint, today

from one_fm.api.v1.utils import response, validate_time
from one_fm.operations.doctype.shift_permission.shift_permission import fetch_approver

DOCTYPE = "Shift Permission"
PENDING = "Pending Approver"
SUBMIT_ACTION = "Submit for Review"
APPROVE_ACTION = "Approve"
REJECT_ACTION = "Reject"
LOG_TYPES = ("IN", "OUT")
VIEWS = ("mine", "to_approve")
MAX_PAGE_LENGTH = 50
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
	"creation",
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
	return any(t.action == APPROVE_ACTION for t in get_transitions(doc))


@frappe.whitelist(methods=["GET"])
def get_form_defaults() -> dict:
	"""Read-only employee details for the form."""
	try:
		employee = _session_employee()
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
				"log_types": list(LOG_TYPES),
				"date": today(),
			},
		)
	except Exception as error:
		return _error(error)


@frappe.whitelist(methods=["GET"])
def get_shift_details(date: str) -> dict:
	"""The shift card the form shows once a date is picked. 404 when there is no shift."""
	try:
		employee = _session_employee()
		details = _shift_details(employee.name, date)
		assignment = frappe.db.get_value(
			"Shift Assignment",
			details.shift_assignment,
			["roster_type", "start_datetime", "end_datetime"],
			as_dict=True,
		)
		return response(
			"Success",
			200,
			{
				"shift": details.shift,
				"shift_type": details.shift_type,
				"shift_assignment": details.shift_assignment,
				"roster_type": assignment.roster_type,
				"start_datetime": assignment.start_datetime,
				"end_datetime": assignment.end_datetime,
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
		# The desk shows only the time that matches the log type. The app requires it
		# (AC-4): without it, approval has nothing to correct the check-in with.
		time_value = arrival_time if log_type == "IN" else leaving_time
		if not time_value or not validate_time(time_value):
			frappe.throw(
				_("Arrival Time is required.") if log_type == "IN" else _("Leaving Time is required.")
			)

		details = _shift_details(employee.name, date)

		doc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"employee": employee.name,
				"date": date,
				"log_type": log_type,
				"reason": reason,
				"arrival_time": time_value if log_type == "IN" else None,
				"leaving_time": time_value if log_type == "OUT" else None,
				"assigned_shift": details.shift_assignment,
				"shift": details.shift,
				"shift_type": details.shift_type,
				"shift_supervisor": details.approver,
			}
		)
		frappe.db.savepoint(SAVEPOINT)
		try:
			doc.insert()
			doc = apply_workflow(doc, SUBMIT_ACTION)
		except Exception:
			frappe.db.rollback(save_point=SAVEPOINT)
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


@frappe.whitelist(methods=["GET"])
def list_shift_permissions(view: str = "mine", start: int = 0, page_length: int = 20) -> dict:
	"""mine: the user's own requests. to_approve: requests waiting on the user."""
	try:
		employee = _session_employee()
		if view not in VIEWS:
			frappe.throw(_("View must be one of: {0}").format(", ".join(VIEWS)))
		page_length = min(max(cint(page_length), 1), MAX_PAGE_LENGTH)
		args = {
			"fields": LIST_FIELDS,
			"order_by": "creation desc",
			"limit_start": max(cint(start), 0),
			"limit_page_length": page_length,
		}

		if view == "mine":
			requests = frappe.get_list(DOCTYPE, filters={"employee": employee.name}, **args)
		else:
			# get_all, because the approver filter is itself the access rule: the list
			# holds only requests that name this user's employee as approver. get_list
			# would apply the approver's Employee user permission and hide the requests
			# of the people they approve for, which the desk still lets them approve.
			requests = frappe.get_all(
				DOCTYPE,
				filters={"shift_supervisor": employee.name, "workflow_state": PENDING, "docstatus": 0},
				**args,
			)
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
	# apply_workflow also checks that the user's roles allow the action, and runs the
	# same side effects as the desk buttons (the check-in correction on Approve).
	frappe.db.savepoint(SAVEPOINT)
	try:
		doc = apply_workflow(doc, action)
	except Exception:
		frappe.db.rollback(save_point=SAVEPOINT)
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
