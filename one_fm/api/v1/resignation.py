import frappe
import json
from frappe import _
from frappe.utils.file_manager import save_file
from frappe.model.workflow import apply_workflow
from one_fm.api.mobile_utils import get_param, get_all_params
from one_fm.api.v1.utils import check_own_employee, handle_attachment_internal
from one_fm.one_fm.doctype.employee_resignation.employee_resignation import get_hr_visit_date


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def resolve_employee_name(employee_id):
    """Resolves a custom employee_id (e.g. '2202025NP191') to the Frappe PK
    (e.g. 'HR-EMP-01873').  Also accepts the PK directly as a fallback."""
    if not employee_id:
        return None
    name = frappe.db.get_value("Employee", {"employee_id": employee_id}, "name")
    if name:
        return name
    if frappe.db.exists("Employee", employee_id):
        return employee_id
    return None


def ensure_own_employee(employee):
    """Refuse a request about an employee who is not the logged-in user."""
    if not check_own_employee(employee):
        frappe.throw(_("You can only do this for your own account."), frappe.PermissionError)



# ---------------------------------------------------------------------------
# Public API endpoints
# ---------------------------------------------------------------------------

@frappe.whitelist()
def create_resignation(
    employee_id=None,
    supervisor=None,
    reason_for_exit=None,
    attachment=None,
    attachment_name=None,
    data=None,
    **kwargs
):
    try:
        p = get_all_params(
            "attachment_name",
            employee_id=employee_id,
            supervisor=supervisor,
            reason_for_exit=reason_for_exit,
            attachment=attachment,
            attachment_name=attachment_name,
        )
        input_id   = p["employee_id"]
        supervisor = p["supervisor"]
        reason     = p["reason_for_exit"]
        attachment = p["attachment"]
        att_name   = p["attachment_name"] or "resignation_letter.png"

        if not attachment:
            frappe.throw(_("Attachment is mandatory for resignation submission"), frappe.ValidationError)

        employee_name = resolve_employee_name(input_id)
        ensure_own_employee(employee_name)
        if not employee_name:
            frappe.throw(f"Employee '{input_id}' not found", frappe.ValidationError)

        employee_user = frappe.db.get_value("Employee", employee_name, "user_id")
        if employee_user != frappe.session.user and not frappe.has_permission("Employee Resignation", ptype="create"):
            frappe.throw(_("Not authorized to submit a resignation for this employee"), frappe.PermissionError)

        emp = frappe.db.get_value(
            "Employee", employee_name,
            ["employee_name", "designation", "project", "department",
             "employment_type", "reports_to"],
            as_dict=True
        )

        # Fetch the employee's linked user_id so the record is owned by them on the desk
        employee_user = frappe.db.get_value("Employee", employee_name, "user_id")

        doc = frappe.new_doc("Employee Resignation")
        doc.owner = employee_user or frappe.session.user
        doc.employee = employee_name
        doc.reason_for_exit = reason
        doc.supervisor = supervisor
        doc.department = emp.get("department")
        doc.employment_type = emp.get("employment_type")
        doc.project_allocation = emp.get("project")
        doc.designation = emp.get("designation")
        # The Frappe workflow is inactive; the process map's "Set State: Draft" step sets workflow_state
        doc.insert()

        # Step 2: Attach the letter (must happen after insert so the doc has a name)
        if attachment:
            if isinstance(attachment, str):
                try:
                    attachment = json.loads(attachment)
                except Exception:
                    pass
            att_data = attachment if isinstance(attachment, dict) else {
                "attachment_name": att_name,
                "attachment": attachment,
            }
            handle_attachment_internal(doc, doc, att_data, "resignation_letter")

        return {"status": "success", "message": _("Resignation saved. Submit it for review."), "name": doc.name}

    except Exception as e:
        frappe.log_error("Create Resignation Error", f"Exception: {str(e)}\n\nTraceback:\n{frappe.get_traceback()}")
        if isinstance(e, frappe.ValidationError) or isinstance(e, frappe.PermissionError):
            raise
        frappe.throw(str(e), frappe.ValidationError)


@frappe.whitelist()
def extend_resignation(
    employee_id: str = None,
    supervisor: str = None,
    reason: str = None,
    extended_date: str = None,
    adjustment_type: str = None,
    resignation_id: str = None,
    # mobile sends {attachment_name, attachment} as an object
    attachment: str | dict = None,
    attachment_name: str = None,
    # mobile can send this as an object too
    data: str | dict = None,
    **kwargs
):
    """Create an Employee Resignation Date Adjustment for the employee's active resignation."""
    try:
        p = get_all_params(
            "attachment",
            employee_id=employee_id,
            supervisor=supervisor,
            resignation_id=resignation_id,
            reason=reason,
            extended_date=extended_date,
            adjustment_type=adjustment_type,
            attachment=attachment,
            attachment_name=attachment_name,
        )
        input_id       = p["employee_id"]
        supervisor     = p["supervisor"]
        reason         = p["reason"]
        extended_date  = p["extended_date"]
        adjustment_type = p["adjustment_type"] or "Extension"
        resignation_id = p["resignation_id"]
        attachment     = p["attachment"]
        att_name       = p["attachment_name"] or "extension_letter.png"

        employee_name = resolve_employee_name(input_id)
        ensure_own_employee(employee_name)
        if not employee_name:
            frappe.throw(f"Employee '{input_id}' not found", frappe.ValidationError)
        if not extended_date:
            frappe.throw("extended_date is required", frappe.ValidationError)

        # Find active resignation if not supplied
        if not resignation_id:
            TERMINAL = ["Resigned", "Cancelled", "Resignation Withdrawn", "Withdrawn"]
            active_resignations = frappe.get_list(
                "Employee Resignation",
                filters={"employee": employee_name, "workflow_state": ["not in", TERMINAL]},
                fields=["name"],
                order_by="creation desc",
                limit=1
            )
            if active_resignations:
                resignation_id = active_resignations[0].name

        if not resignation_id:
            frappe.throw("No active resignation found to extend", frappe.ValidationError)

        active_doc = frappe.get_doc("Employee Resignation", resignation_id)
        ensure_own_employee(active_doc.employee)
        employee_user = frappe.db.get_value("Employee", employee_name, "user_id")

        ext = frappe.new_doc("Employee Resignation Date Adjustment")
        ext.owner = employee_user or frappe.session.user
        ext.employee_resignation = resignation_id
        ext.employee = active_doc.employee
        ext.supervisor = supervisor or active_doc.supervisor
        ext.extended_relieving_date = extended_date
        ext.adjustment_type = adjustment_type
        ext.reason = reason or "Adjustment requested by employee"
        # Do NOT set workflow_state before insert — Frappe sets it to the
        # workflow's initial state ('Draft') automatically

        ext.insert()

        # Attach letter after insert so the doc has a name
        if attachment:
            if isinstance(attachment, dict):
                att_data = attachment
            else:
                try:
                    att_json = json.loads(attachment)
                    if isinstance(att_json, list):
                        att_json = att_json[0]
                    att_data = att_json if isinstance(att_json, dict) else {"attachment_name": att_name, "attachment": attachment}
                except Exception:
                    att_data = {"attachment_name": att_name, "attachment": attachment}

            handle_attachment_internal(ext, ext, att_data, "extension_letter")

        # Advance from Draft to Pending Supervisor now that the letter is attached
        ext.reload()
        apply_workflow(ext, "Submit for Review")

        return {
            "status": "success",
            "message": "Resignation adjustment submitted successfully",
            "name": ext.name
        }

    except Exception as e:
        frappe.log_error("Extension Error", frappe.get_traceback())
        frappe.throw(str(e), frappe.ValidationError)


@frappe.whitelist()
def withdraw_resignation(
    employee_id: str = None,
    reason: str = None,
    # mobile sends {attachment_name, attachment} as an object
    attachment: str | dict = None,
    attachment_name: str = None,
    employee_resignation: str = None,
    supervisor: str = None,
    # mobile can send this as an object too
    data: str | dict = None,
    **kwargs
):
    try:
        p = get_all_params(
            "attachment",
            employee_id=employee_id,
            reason=reason,
            employee_resignation=employee_resignation,
            supervisor=supervisor,
            attachment=attachment,
            attachment_name=attachment_name,
        )
        input_id   = p["employee_id"]
        reason     = p["reason"]
        attachment = p["attachment"]
        att_name   = p["attachment_name"] or "withdrawal_letter.png"
        employee_resignation_id = p["employee_resignation"]
        supervisor_id = p["supervisor"]

        employee_name = resolve_employee_name(input_id)
        ensure_own_employee(employee_name)
        if not employee_name:
            frappe.throw(f"Employee '{input_id}' not found", frappe.ValidationError)

        # Find the most recent active resignation
        TERMINAL = ["Resigned", "Cancelled", "Resignation Withdrawn", "Withdrawn"]
        active_resignations = frappe.get_list(
            "Employee Resignation",
            filters={"employee": employee_name, "workflow_state": ["not in", TERMINAL]},
            fields=["name"],
            order_by="creation desc",
            limit=1
        )
        
        active_doc = None
        if active_resignations:
            active_doc = frappe.get_doc("Employee Resignation", active_resignations[0].name)

        if not active_doc:
            frappe.throw("No active resignation found to withdraw", frappe.ValidationError)

        employee_user = frappe.db.get_value("Employee", employee_name, "user_id")
        withdrawal = frappe.new_doc("Employee Resignation Withdrawal")
        withdrawal.owner = employee_user or frappe.session.user
        withdrawal.employee_resignation = active_doc.name
        withdrawal.employee = active_doc.employee
        withdrawal.reason = reason or "Employee-initiated withdrawal"
        # Do NOT set workflow_state before insert — Frappe sets it to the
        # workflow's initial state ('Draft') automatically

        withdrawal.insert()

        if attachment:
            if isinstance(attachment, dict):
                att_data = attachment
            else:
                try:
                    att_json = json.loads(attachment)
                    if isinstance(att_json, list):
                        att_json = att_json[0]
                    att_data = att_json if isinstance(att_json, dict) else {"attachment_name": att_name, "attachment": attachment}
                except Exception:
                    att_data = {"attachment_name": att_name, "attachment": attachment}

            handle_attachment_internal(withdrawal, withdrawal, att_data, "resignation_withdrawal_letter")

        # The process map opened a Draft task for the owner on insert; completing it moves the withdrawal on.
        submit_for_review("Employee Resignation Withdrawal", withdrawal.name)

        # Notify offboarding officer
        try:
            offboarding_officer = frappe.db.get_single_value(
                "HR Settings", "offboarding_officer"
            ) if frappe.db.exists("DocType", "HR Settings") else None
            if offboarding_officer:
                frappe.share.add(
                    "Employee Resignation Withdrawal", withdrawal.name,
                    user=offboarding_officer, read=1, notify=1,
                    flags={"ignore_share_permission": True}
                )
        except Exception:
            pass

        return {"status": "success", "message": "Withdrawal submitted", "name": withdrawal.name}

    except Exception as e:
        frappe.log_error("Withdrawal Error", frappe.get_traceback())
        frappe.throw(str(e), frappe.ValidationError)


def submit_for_review(doctype: str, name: str):
    """Complete the owner's waiting "Submit for Review" task of the record's process map.

    The map's Check Submit gate sends the task back with a comment when the record needs fixing;
    that comment is thrown so the mobile app shows it.
    """
    task = get_waiting_task(doctype, name, "Submit for Review")
    if not task:
        frappe.throw(_("{0} {1} was saved as a draft but could not be submitted for review.").format(_(doctype), name))
    complete_waiting_task(task, "Submit for Review")
    if get_waiting_task(doctype, name, "Submit for Review"):
        reason = frappe.db.get_value(
            "Comment",
            {"reference_doctype": doctype, "reference_name": name, "comment_type": "Comment"},
            "content",
            order_by="creation desc",
        )
        frappe.throw(frappe.utils.strip_html((reason or _("{0} {1} could not be submitted for review.").format(_(doctype), name)).replace("<br>", "\n")))


def get_waiting_task(doctype: str, name: str, action: str):
    """The Processa task of the record the session user can action with `action`, or None."""
    from processa.api.instances import get_active_bpmn_tasks

    return next(
        (
            task for task in get_active_bpmn_tasks(doctype, name)
            if task.get("can_action") and any(d.get("action") == action for d in task.get("task_actions_detail") or [])
        ),
        None,
    )


def complete_waiting_task(task: dict, action: str):
    from processa.api.instances import complete_task

    return complete_task(task["instance_name"], task["task_id"], frappe.as_json({"action": action}))


@frappe.whitelist()
def get_supervisor_dropdown():
    return frappe.get_all(
        "User",
        filters={"enabled": 1, "user_type": "System User"},
        fields=["name", "full_name"]
    )


@frappe.whitelist()
def get_my_active_resignation(employee_id: str | None = None, **kwargs):
    """Returns a single resignation record the employee should act on next,
    prioritising states that require employee action over waiting states."""
    input_id = get_param("employee_id", employee_id)
    employee_name = resolve_employee_name(input_id)
    ensure_own_employee(employee_name)
    if not employee_name:
        return None

    employee_user = frappe.db.get_value("Employee", employee_name, "user_id")
    if employee_user != frappe.session.user and not frappe.has_permission("Employee Resignation", ptype="read"):
        frappe.throw(_("Not authorized to view this employee's active resignation"), frappe.PermissionError)

    EMPLOYEE_ACTION_STATES = ["Pending Relieving Date Correction", "Draft"]
    TERMINAL_STATES = {"Resigned", "Cancelled", "Resignation Withdrawn", "Withdrawn"}



    resignations = frappe.get_list(
        "Employee Resignation",
        filters={"employee": employee_name, "workflow_state": ["not in", list(TERMINAL_STATES)]},
        fields=["name", "workflow_state", "resignation_initiation_date", "relieving_date", "creation"],
        order_by="creation desc"
    )

    if not resignations:
        return None

    record = next(
        (r for r in resignations if r["workflow_state"] in EMPLOYEE_ACTION_STATES),
        resignations[0],
    )
    record["withdrawal_state"] = frappe.db.get_value(
        "Employee Resignation Withdrawal",
        {"employee_resignation": record["name"]},
        "workflow_state",
        order_by="creation desc",
    )
    record["hr_visit_date"] = get_hr_visit_date(record["relieving_date"])
    return record


@frappe.whitelist()
def get_all_my_resignations(employee_id=None, **kwargs):
    """Returns all non-terminal resignation records for the employee."""
    input_id = get_param("employee_id", employee_id)
    employee_name = resolve_employee_name(input_id)
    ensure_own_employee(employee_name)
    if not employee_name:
        return []

    TERMINAL_STATES = {"Resigned", "Cancelled", "Resignation Withdrawn", "Withdrawn"}
    EMPLOYEE_ACTION_STATES = ["Pending Relieving Date Correction", "Draft"]

    resignations = frappe.get_list(
        "Employee Resignation",
        filters={"employee": employee_name},
        fields=["name", "workflow_state", "resignation_initiation_date", "relieving_date", "creation"],
        order_by="creation desc"
    )
    for record in resignations:
        record["hr_visit_date"] = get_hr_visit_date(record["relieving_date"])

    return resignations


@frappe.whitelist()
def get_resignation_by_name(resignation_id: str = None, **kwargs):
    """Return one Employee Resignation belonging to the session user's employee."""
    resignation_id = get_param("resignation_id", resignation_id)
    if not resignation_id:
        frappe.throw(_("resignation_id is required"), frappe.ValidationError)

    employee_name = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
    if not employee_name:
        frappe.throw(_("No employee record linked to the current user"), frappe.ValidationError)

    records = frappe.get_list(
        "Employee Resignation",
        filters={"name": resignation_id, "employee": employee_name},
        fields=["name", "workflow_state", "resignation_initiation_date", "relieving_date", "creation"],
        limit=1
    )
    if not records:
        frappe.throw(_("Resignation record not found"), frappe.DoesNotExistError)

    record = records[0]
    record["hr_visit_date"] = get_hr_visit_date(record["relieving_date"])
    return record


@frappe.whitelist()
def get_employee_supervisor(employee_id: str = None, **kwargs):
    from one_fm.utils import get_approver
    input_id = get_param("employee_id", employee_id)
    employee_name = resolve_employee_name(input_id)
    ensure_own_employee(employee_name)
    if not employee_name:
        return {}

    # Corporate hires have no Operations Manager step -- their "Supervisor" is
    # really their Line Manager (matches the ERP desk's own relabeling on
    # Employee Resignation / Withdrawal / Date Adjustment).
    shift_working = frappe.db.get_value("Employee", employee_name, "shift_working") or 0

    approver_name = get_approver(employee_name, skip_shift_supervisor=True)
    if not approver_name:
        return {"shift_working": shift_working}

    supervisor = frappe.db.get_value(
        "Employee", approver_name,
        ["user_id", "employee_name"], as_dict=True
    )
    if supervisor and supervisor.get("user_id"):
        return {
            "user_id": supervisor.get("user_id"),
            "full_name": supervisor.get("employee_name"),
            "shift_working": shift_working,
        }
    return {"shift_working": shift_working}
