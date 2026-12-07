"""Mobile endpoints for Attendance Request.

The form follows the desk Attendance Request: the same fields, and the same rules,
which live in AttendanceRequestOverride and are not repeated here. The employee is
always the logged-in user's own record, never one passed in by the app.
"""

import frappe
from frappe import _
from frappe.model.workflow import apply_workflow, get_transitions
from frappe.utils import cint, today

from one_fm.api.v1.utils import response
from one_fm.utils import get_approver

DOCTYPE = "Attendance Request"
PENDING = "Pending Approval"
SUBMIT_ACTION = "Submit for Review"
APPROVE_ACTION = "Approve"
REJECT_ACTION = "Reject"
REASONS = ("Work From Home", "On Duty")
VIEWS = ("mine", "to_approve")
MAX_PAGE_LENGTH = 50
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
	"creation",
]
DETAIL_FIELDS = LIST_FIELDS + [
	"department",
	"company",
	"shift",
	"include_holidays",
	"explanation",
	"approver",
	"approver_name",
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
	the desk lets act on it (AttendanceRequestOverride.reports_to)."""
	if not name or not frappe.db.exists(DOCTYPE, name):
		frappe.throw(_("Attendance Request {0} not found.").format(name), frappe.DoesNotExistError)
	doc = frappe.get_doc(DOCTYPE, name)
	if doc.employee != employee.name and doc.approver_user != frappe.session.user and not doc.reports_to():
		frappe.throw(_("You are not allowed to view this Attendance Request."), frappe.PermissionError)
	return doc


def _can_act(doc) -> bool:
	"""True when the desk would show this user the Approve action on the request."""
	if doc.workflow_state != PENDING or not doc.reports_to():
		return False
	return any(t.action == APPROVE_ACTION for t in get_transitions(doc))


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
	half_day: int = 0,
	half_day_date: str | None = None,
	shift: str | None = None,
	include_holidays: int = 0,
	explanation: str | None = None,
) -> dict:
	"""Create the request and send it for approval in one step."""
	try:
		employee = _session_employee()
		if reason not in REASONS:
			frappe.throw(_("Reason must be one of: {0}").format(", ".join(REASONS)))
		half_day = cint(half_day)
		if half_day and not half_day_date:
			frappe.throw(_("Half Day Date is required for a half day request."))

		doc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"employee": employee.name,
				"reason": reason,
				"from_date": from_date,
				"to_date": to_date,
				"half_day": half_day,
				# A switched-off half day never keeps a date.
				"half_day_date": half_day_date if half_day else None,
				# Only shift-working employees are offered the field.
				"shift": shift if cint(employee.shift_working) and shift else None,
				"include_holidays": cint(include_holidays),
				"explanation": explanation,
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
				"message": _("Your Attendance Request has been submitted"),
			},
		)
	except Exception as error:
		return _error(error)


@frappe.whitelist(methods=["GET"])
def list_attendance_requests(view: str = "mine", start: int = 0, page_length: int = 20) -> dict:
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
			# get_all, because the approver filter is itself the access rule: the
			# list holds only requests that name this user as approver. get_list
			# would hide a shift supervisor's requests that sit outside their
			# reports_to tree, which the desk still lets them approve.
			requests = frappe.get_all(
				DOCTYPE,
				filters={"approver_user": frappe.session.user, "workflow_state": PENDING, "docstatus": 0},
				**args,
			)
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
	if not doc.reports_to():
		frappe.throw(_("Only the approver can act on this Attendance Request."), frappe.PermissionError)
	# apply_workflow also checks that the user's roles allow the action.
	frappe.db.savepoint(SAVEPOINT)
	try:
		doc = apply_workflow(doc, action)
	except Exception:
		frappe.db.rollback(save_point=SAVEPOINT)
		raise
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
