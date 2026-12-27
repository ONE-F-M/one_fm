# Copyright (c) 2023, ONE FM and contributors
# For license information, please see license.txt
from datetime import datetime, timedelta

from frappe.model.document import Document
from one_fm.processor import sendemail
import frappe
from frappe import _
from frappe.utils import add_days, escape_html, format_date, getdate, now, today
from one_fm.utils import fetch_attendance_manager_user, production_domain

# Fields copied from the grace-period source Attendance Check (the check linked
# to the active Attendance Check Action) onto a new Attendance Check while the
# grace period is active. Justification, questionnaire answers and the resulting
# action, so the supervisor never re-enters the same justification each day.
GRACE_COPY_FIELDS = (
    "justification",
    "is_the_mobile_specification_up_to_the_standard",
    "is_the_employee_physically_onsite",
    "were_proper_permissions_given_to_the_app",
    "is_the_employee_assigned_to_the_correct_shift",
    "did_the_employee_try_to_check_in_outside_working_hours",
    "mobile_brand",
    "mobile_model",
    "other_reason",
    "action",
)


class AttendanceCheck(Document):
    def before_insert(self):
        self.validate_duplicate()

    def validate_duplicate(self):
        attendance_exist = frappe.db.get_value(
            self.doctype,
            {
                'employee':self.employee,
                'date':self.date,
                'roster_type':self.roster_type
            },
            ["name", "workflow_state"],
            as_dict=1
        )
        if attendance_exist:
            msg = f"""Attendance Check already exist for {self.employee} on {self.date} with name {attendance_exist.name}"""
            frappe.throw(msg)

    def update_employee_checkin_records(self):
        if self.attendance_status == "Present":
            employment_type = frappe.db.get_value("Employee", self.employee, "employment_type")
            if employment_type == "Full-time":
                if self.checkin_record:
                    self.update_employee_checkin(self.checkin_record, self.start_time)
                else:
                    self.create_employee_checkin_record(self.start_time, "IN")
                if self.checkout_record:
                    self.update_employee_checkin(self.checkout_record, self.end_time)
                else:
                    self.create_employee_checkin_record(self.end_time, "OUT")

    def update_employee_checkin(self, checkin_name, time):
        frappe.db.set_value("Employee Checkin", checkin_name, {
            "time": time,
            "source": "Attendance Check"
        })

    def create_employee_checkin_record(self, time, log_type):
        existing_checkin = self.get_existing_employee_checkin(time, log_type)
        if existing_checkin:
            self.update_employee_checkin(existing_checkin, time)
            return
        checkin = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.employee,
            "time": time,
            "log_type": log_type,
            "shift_assignment": self.shift_assignment,
            "source": "Attendance Check"
        })
        checkin.flags.from_attendance_check = True
        checkin.insert(ignore_permissions=True)

    def get_existing_employee_checkin(self, time, log_type):
        return frappe.db.get_value(
            "Employee Checkin",
            {
                "employee": self.employee,
                "time": time
            }
        )

    def mark_attendance(self):
        attendance = None
        if getattr(self, "attendance", None):
            linked_attendance = frappe.db.get_value(
                "Attendance",
                self.attendance,
                ["status", "name", "docstatus"],
                as_dict=1
            )
            if linked_attendance and linked_attendance.docstatus < 2:
                attendance = linked_attendance

        if not attendance:
            attendance = self.get_existing_attendance()

        if attendance:
            self.update_existing_attendance_record(attendance)
            attendance_name = attendance.name
        else:
            attendance_name = self.create_new_attendance_record()

        self.verify_attendance_marked(attendance_name)

    def verify_attendance_marked(self, attendance_name):
        """Stop the approval when the Attendance did not end up on the approved status.

        An approval that finishes while the Attendance is still Absent goes straight into
        salaries unnoticed (HD 1989383, HD 1999534). frappe.throw raises a ValidationError,
        which the Processa runtime treats as a form check and rolls back, so the approver
        sees the message and can approve again.
        """
        status = frappe.db.get_value("Attendance", attendance_name, "status") if attendance_name else None
        if status != self.attendance_status:
            frappe.throw(
                _("Attendance for {0} on {1} is {2}, not {3}. The approval was not saved, please approve again.").format(
                    self.employee_name or self.employee,
                    format_date(self.date),
                    _(status) if status else _("not marked"),
                    _(self.attendance_status),
                ),
                title=_("Attendance Not Updated"),
            )

    def get_existing_attendance(self):
        return frappe.db.get_value(
            "Attendance",
            {
                "attendance_date": self.date,
                "employee": self.employee,
                "docstatus": ["<", 2],
                "roster_type": self.roster_type
            },
            ["status", "name"],
            as_dict=1
        )

    def update_existing_attendance_record(self, attendance):
        if attendance.status != self.attendance_status:
            working_hours = self.get_shift_working_hours(self.shift_assignment)
            frappe.db.set_value("Attendance", attendance.name, {
                "status": self.attendance_status,
                "reference_doctype": self.doctype,
                "reference_docname": self.name,
                "working_hours": working_hours,
                "comment": "Updated from Attendance Check"
            }, update_modified=True)

    def create_new_attendance_record(self):
        attendance = frappe.new_doc("Attendance")
        attendance.employee = self.employee
        attendance.employee_name = self.employee_name
        attendance.attendance_date = self.date
        attendance.status = self.attendance_status
        attendance.roster_type = self.roster_type
        attendance.reference_doctype = self.doctype
        attendance.reference_docname = self.name
        attendance.comment = "Created from Attendance Check"

        if not frappe.db.get_value("Employee", self.employee, "attendance_by_timesheet"):
            # Set shift assignmet to attendance recod
            if self.shift_assignment:
                attendance.shift_assignment = self.shift_assignment
            else:
                shift_assignment = frappe.db.exists("Shift Assignment", {
                        'employee':self.employee, 'start_date':self.date, 'roster_type':self.roster_type
                    })
                if shift_assignment:
                    attendance.shift_assignment = shift_assignment

            if attendance.shift_assignment and attendance.status=='Present':
                attendance.working_hours = self.get_shift_working_hours(attendance.shift_assignment)
        if not attendance.working_hours and attendance.status != 'Day Off':
            attendance.working_hours = 8 if self.attendance_status == 'Present' else 0
        attendance.insert(ignore_permissions=True)
        attendance.submit()
        return attendance.name

    def get_shift_working_hours(self, shift_assignment=False):
        working_hours=0
        if shift_assignment:
            shift = frappe.db.get_value("Shift Assignment", shift_assignment, 'shift')
            if shift:
                working_hours = frappe.db.get_value("Operations Shift", shift, 'duration')
        else:
            working_hours = 8 if self.attendance_status == 'Present' else 0
        return working_hours

def _create_attendance_check_action_doc(attendance_check):
    """Background job: create a Draft Attendance Check Action for an Attendance Check
    whose action is 'Issue a New Mobile'.

    Args:
        attendance_check (str): Name of the source Attendance Check.
    """
    try:
        # Skip if an action already exists for this check (re-submit / retry safety).
        if frappe.db.exists("Attendance Check Action", {"attendance_check": attendance_check}):
            return

        source = frappe.db.get_value(
            "Attendance Check",
            attendance_check,
            ["employee", "date", "action"],
            as_dict=True,
        )
        if not source or source.action != "Issue a New Mobile":
            return

        # Skip if the employee already has an open (not Closed) Attendance Check
        # Action - a new one may only start once the previous lifecycle is Closed.
        from one_fm.one_fm.doctype.attendance_check_action.attendance_check_action import (
            get_open_action_for_employee,
        )

        if get_open_action_for_employee(source.employee):
            return

        # The Attendance Check Action is named HR-ACA-{employee}_{start_date}; guard
        # against a name collision from another roster type on the same day.
        expected_name = f"HR-ACA-{source.employee}_{source.date}"
        if frappe.db.exists("Attendance Check Action", expected_name):
            return

        action_doc = frappe.new_doc("Attendance Check Action")
        action_doc.attendance_check = attendance_check
        action_doc.employee = source.employee
        action_doc.action = "Issue a New Mobile"
        action_doc.start_date = source.date
        action_doc.status = "Draft"
        # Route the draft to the default Action Owner configured in HR Settings.
        action_doc.assigned_to = frappe.db.get_single_value(
            "HR Settings", "attendance_check_action_user"
        )
        action_doc.insert(ignore_permissions=True)

        frappe.db.commit()
    except Exception:
        frappe.log_error(
            title="Attendance Check Action Creation Failed",
            message=f"Attendance Check: {attendance_check}\n{frappe.get_traceback()}",
        )


@frappe.whitelist()
def get_grace_period_prefill(employee: str, date: str) -> dict:
    """Return the Justification, questionnaire answers and Action to auto-fill a
    new Attendance Check when the employee is inside an active grace period.

    Called by the client script the moment the supervisor selects an Attendance
    Status of "Present". Returns an empty dict when no grace period is active.

    Args:
        employee (str): Employee the Attendance Check is for.
        date (str): The Attendance Check's date (business day being justified).
    """
    # get_list-style permission gate: only users who may read Attendance Check
    # can pull another check's justification onto a new one.
    frappe.has_permission("Attendance Check", "read", throw=True)

    from one_fm.one_fm.doctype.attendance_check_action.attendance_check_action import (
        get_active_grace_action,
    )

    action = get_active_grace_action(employee, date)
    if not action or not action.get("attendance_check"):
        return {}

    source = frappe.db.get_value(
        "Attendance Check",
        action.get("attendance_check"),
        list(GRACE_COPY_FIELDS),
        as_dict=True,
    )
    if not source:
        return {}

    data = {field: source.get(field) for field in GRACE_COPY_FIELDS if source.get(field)}
    if not data:
        return {}

    data["grace_action"] = action.get("name")
    return data


@frappe.whitelist()
def check_attendance_manager(email: str) -> bool:
    return (frappe.db.get_value("Employee", {"user_id": email}) == frappe.db.get_single_value("ONEFM General Setting", "attendance_manager")) or (frappe.session.user == "Administrator")

def attendance_check_pending_approval_check():
    pending_approval_attendance_checks = get_pending_approval_attendance_check(48)
    if pending_approval_attendance_checks and len(pending_approval_attendance_checks) > 0:
        # Issue Penalty to the assigned approver
        issue_penalty_to_the_assigned_approver(pending_approval_attendance_checks)
        # Assign the attendance checks to attendance manager for approval
        assign_attendance_manager(pending_approval_attendance_checks)

        frappe.db.commit()

def get_pending_approval_attendance_check(hours):
    # Method to get list of attendance check, which is in panding approval state after a given hours
    date_time = datetime.strptime(now(), '%Y-%m-%d %H:%M:%S.%f') - timedelta(hours=hours)
    return  frappe.db.sql("""
        select
            name, _assign as assign_to
        from
            `tabAttendance Check`
        where
            creation <= %s
            and
            docstatus = 0

    """, (date_time), as_dict=1)


def issue_penalty_to_the_assigned_approver(pending_approval_attendance_checks):
    try:
        approvers = {}
        for pending_approval_attendance_check in pending_approval_attendance_checks:

            if pending_approval_attendance_check.get('assign_to'):
                assign_to = frappe.parse_json(pending_approval_attendance_check.assign_to)
                if assign_to and len(assign_to) > 0:
                    if assign_to[0] in approvers:
                        approvers[assign_to[0]] += ", "+pending_approval_attendance_check.name
                    else:
                        approvers[assign_to[0]] = pending_approval_attendance_check.name

        penalty_type = frappe.db.get_single_value("ONEFM General Setting", "att_check_approver_penalty_type")
        for approver in approvers:
            note = "There are attendance check not approved "+approvers[approver]
            approver_employee = frappe.db.get_values(
                "Employee",
                {"user_id": approver},
                ['name', 'employee_name', 'designation'],
                as_dict=True
            )
            if approver_employee and len(approver_employee)>0:
                penalty = frappe.get_doc({
                    "doctype": "Penalty",
                    "penalty_issuance_time": now(),
                    "recipient_employee": approver_employee[0].name,
                    "recipient_name": approver_employee[0].employee_name,
                    "recipient_designation": approver_employee[0].designation,
                    "recipient_user": approver,
                })
                penalty_details = penalty.append("penalty_details")
                penalty_details.penalty_type = penalty_type
                penalty_details.exact_notes = note
                penalty.save(ignore_permissions=True)
    except:
        frappe.log_error(title = "Error Creating Penalty Documents",message = frappe.get_traceback())

def fetch_existing_todos(manager):
    """Fetch the existing todos for attendance checks assigned to the attendance manager
    Args:
        manager (Str): User
    """
    existing_todos = frappe.get_all("ToDo",{'allocated_to':manager,'status':'Open','reference_type':'Attendance Check'},['reference_name'])
    return [i.reference_name for i in existing_todos]


def create_split_query(todos,limit,manager,today,today_datetime):
    """
    This is to mitigate max_allowed_packet errors when the query size is too large
    Args:
        todos (_type_): all todos
        limit (int): the number of todos per string
    """
    def create_sql_query(sublist):
        values = []
        for d in sublist:
            vals = f"""
                '{manager}_{d.name}',
                 '{manager}',
                 'Attendance Check',
                 '{d.name}',
                 "Assignment for Attendance Check {d.name}",
                 'Medium',
                 'Open',
                 '{today}',
                "Administrator",
                "Action",
                "Administrator",
                '{today_datetime}',
               '{today_datetime}'
               """
            values.append(f"({vals})")
        query = """ INSERT INTO `tabToDo`
                (`name`,`allocated_to`, `reference_type`, `reference_name`,
                `description`, `priority`,`status`, `date`,`owner`,`type`,`assigned_by`,`creation`, `modified`)
                VALUES """ + ', '.join(values)
        return query

    split_lists = [todos[i:i + limit] for i in range(0, len(todos), limit)]

    # Creating SQL query strings for each sublist
    sql_queries = [create_sql_query(sublist) for sublist in split_lists]

    return sql_queries

def create_todos(manager,todos):
    """Create todos for the attendance manager
      Using this approach because there a potential for over 50k entries and timeout

    Args:
        manager (str): attenance manager user
        todos (list): a list of dicts with todo details
    """
    try:
        today = frappe.utils.getdate()
        today_datetime = frappe.utils.get_datetime()

        if len(todos)>10000:
            # Query needs to be split to avoid max query package error
            split_query =create_split_query(todos,10000,manager,today,today_datetime)
            for each in split_query:
                frappe.db.sql(each,values=[])
        else:
            query = """
                INSERT INTO
                    `tabToDo`
                    (
                        `name`,`allocated_to`, `reference_type`, `reference_name`,`description`, `priority`,
                        `status`, `date`, `assigned_by`,`creation`, `modified`,`type`,`owner`
                    )
                VALUES
            """
            query_body = """"""
            for each in todos:
                query_body+= f"""
                        (
                            "{'_'.join([manager,each.name])}", "{manager}", "{'Attendance Check'}", "{each.name}",
                            "Assignment for Attendance Check {each.name}", "{'Medium'}", "{'Open'}", '{today}',
                            "Administrator",'{today_datetime}','{today_datetime}',"Action","Administrator"
                        ),"""
            if query_body:
                query += query_body[:-1]
                frappe.db.sql(query,values=[])
        frappe.db.commit()
    except:
        frappe.log_error(title = "Error Assigning to Attendance Manager",message = frappe.get_traceback())

def notify_manager(manager):
    """Notify the manager that new todos have been created for them

    Args:
        manager (str): attendance manager
    """
    try:
        page_link = frappe.utils.get_url()+f'/app/todo?date={frappe.utils.get_date_str(frappe.utils.getdate())}&allocated_to={manager}'
        msg = frappe.render_template('one_fm/templates/emails/attendance_manager_todo_assignment.html', context={"manager": manager,'page_link':page_link})
        sendemail(recipients= [manager], content=msg, subject="Pending Attendance Checks")
    except:
        frappe.log_error(title = "Error Notifying  Attendance Manager",message = frappe.get_traceback())





def assign_attendance_manager(pending_approval_attendance_checks):
    attendance_manager_user = fetch_attendance_manager_user()
    if attendance_manager_user:
        existing_todos = fetch_existing_todos(attendance_manager_user)
        filtered_pending_approval_attendance_check = [i for i in pending_approval_attendance_checks if i.name not in existing_todos ]
        create_todos(attendance_manager_user,filtered_pending_approval_attendance_check)
        if filtered_pending_approval_attendance_check:
            notify_manager(attendance_manager_user)


def get_attendance_mismatches(attendance_date=None, lookback_days=30):
    """Return the two ways an Attendance can reach payroll without a matching Attendance Check.

    approved_not_applied: approved checks of the last ``lookback_days`` days whose submitted
        Attendance is missing or on another status (the approval did not apply).
    absent_without_check: submitted Absent Attendance on ``attendance_date`` that has no
        Attendance Check at all, so nobody reviews it (HD 1999534).
    """
    attendance_date = getdate(attendance_date or add_days(today(), -1))
    AttendanceCheck = frappe.qb.DocType("Attendance Check")
    Attendance = frappe.qb.DocType("Attendance")

    approved_not_applied = (
        frappe.qb.from_(AttendanceCheck)
        .left_join(Attendance)
        .on(
            (Attendance.employee == AttendanceCheck.employee)
            & (Attendance.attendance_date == AttendanceCheck.date)
            & (Attendance.roster_type == AttendanceCheck.roster_type)
            & (Attendance.docstatus == 1)
        )
        .select(
            AttendanceCheck.name.as_("attendance_check"),
            AttendanceCheck.employee,
            AttendanceCheck.employee_name,
            AttendanceCheck.date,
            AttendanceCheck.attendance_status,
            Attendance.name.as_("attendance"),
            Attendance.status.as_("attendance_status_marked"),
        )
        .where(AttendanceCheck.docstatus == 1)
        .where(AttendanceCheck.date[add_days(attendance_date, -lookback_days) : attendance_date])
        .where(AttendanceCheck.attendance_status.notnull())
        .where(AttendanceCheck.attendance_status.notin(["", "On Leave"]))
        .where(Attendance.name.isnull() | (Attendance.status != AttendanceCheck.attendance_status))
        .orderby(AttendanceCheck.date)
    ).run(as_dict=True)

    absent_without_check = (
        frappe.qb.from_(Attendance)
        .left_join(AttendanceCheck)
        .on(
            (AttendanceCheck.employee == Attendance.employee)
            & (AttendanceCheck.date == Attendance.attendance_date)
            & (AttendanceCheck.roster_type == Attendance.roster_type)
        )
        .select(
            Attendance.name.as_("attendance"),
            Attendance.employee,
            Attendance.employee_name,
            Attendance.attendance_date,
            Attendance.comment,
        )
        .where(Attendance.docstatus == 1)
        .where(Attendance.status == "Absent")
        .where(Attendance.attendance_date == attendance_date)
        .where(AttendanceCheck.name.isnull())
        .orderby(Attendance.employee)
    ).run(as_dict=True)

    return {
        "attendance_date": attendance_date,
        "approved_not_applied": approved_not_applied,
        "absent_without_check": absent_without_check,
    }


def notify_attendance_mismatches(attendance_date=None):
    """Daily safety net before payroll: email the Attendance Manager every Attendance that
    disagrees with its Attendance Check, or that is Absent with no check at all."""
    # Same gate as the Attendance Check creation: staging and test sites must not email HR
    if not production_domain():
        return
    mismatches = get_attendance_mismatches(attendance_date)
    approved_not_applied = mismatches["approved_not_applied"]
    absent_without_check = mismatches["absent_without_check"]
    if not (approved_not_applied or absent_without_check):
        return

    recipient = fetch_attendance_manager_user()
    if not recipient:
        return

    lines = []
    if approved_not_applied:
        lines.append("<b>" + _("Approved Attendance Checks whose Attendance does not match") + "</b>")
        for row in approved_not_applied:
            lines.append(
                _("{0}: {1} on {2}, check {3}, attendance {4}").format(
                    row.attendance_check,
                    escape_html(row.employee_name or row.employee),
                    format_date(row.date),
                    _(row.attendance_status),
                    (row.attendance + " " + _(row.attendance_status_marked)) if row.attendance else _("not marked"),
                )
            )
    if absent_without_check:
        lines.append("<b>" + _("Absent Attendance with no Attendance Check on {0}").format(
            format_date(mismatches["attendance_date"])) + "</b>")
        for row in absent_without_check:
            lines.append(
                _("{0}: {1}, {2}").format(
                    row.attendance, escape_html(row.employee_name or row.employee), escape_html(row.comment or "")
                )
            )

    sendemail(
        recipients=[recipient],
        subject=_("Attendance to review before payroll"),
        message="<br>".join(lines),
        is_scheduler_email=True,
    )
