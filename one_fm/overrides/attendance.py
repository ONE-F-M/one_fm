import pandas as pd
import frappe, erpnext
from frappe import _
from frappe.utils import (
    nowtime, cstr, getdate, get_datetime, cint, add_to_date,
    datetime, get_fullname
)
from datetime import date as p_date
from hrms.hr.doctype.attendance.attendance import *
from one_fm.one_fm.processa_rules import require_rule
from one_fm.utils import get_holiday_today
from frappe.model import table_fields

class AttendanceOverride(Attendance):
    def onload(self):
        self.set_onload("can_correct", not correction_refusal(self))

    def validate(self):
        require_rule("Validate Check Status Rules", "check_status_rules", self)
        require_rule("Validate Block Duplicates", "check_duplicates", self)
        require_rule("Validate Check Leave And Hours", "check_leave_and_hours", self)

    def before_save(self):
        require_rule("Before Save Fill Shift Details", "fill_shift_details", self)

    def after_insert(self):
        require_rule("After Insert Set Day Off OT Relief", "set_day_off_ot_and_relief", self)

    def validate_update_after_submit(self):
        db_values = frappe.get_doc(self.doctype, self.name).as_dict()
        editable = require_rule("Validate Check Leave And Hours", "editable_after_submit", frappe.get_roles())

        for key in self.as_dict():
            df = self.meta.get_field(key)
            db_value = db_values.get(key)
            if key in editable:
                continue

            if df and not df.allow_on_submit and (self.get(key) or db_value):
                if df.fieldtype in table_fields:
                    # just check if the table size has changed
                    # individual fields will be checked in the loop for children
                    self_value = len(self.get(key))
                    db_value = len(db_value)

                else:
                    self_value = self.get_value(key)
                # Postgres stores values as `datetime.time`, MariaDB as `timedelta`
                if isinstance(self_value, datetime.timedelta) and isinstance(db_value, datetime.time):
                    db_value = datetime.timedelta(
                        hours=db_value.hour,
                        minutes=db_value.minute,
                        seconds=db_value.second,
                        microseconds=db_value.microsecond,
                    )
                if self_value != db_value:
                    frappe.throw(
                        _("{0} Not allowed to change {1} after submission from {2} to {3}").format(
                            f"Row #{self.idx}:" if self.get("parent") else "",
                            frappe.bold(_(df.label)),
                            frappe.bold(db_value),
                            frappe.bold(self_value),
                        ),
                        frappe.UpdateAfterSubmitError,
                        title=_("Cannot Update After Submit"),
                    )

    def on_submit(self):
        self.start_holiday_map()

    def on_cancel(self):
        super().on_cancel()
        # Frappe refuses the cancel while the Additional Salary of this row is submitted, so this is never queued.
        self.start_holiday_map()

    def start_holiday_map(self):
        from processa.processa_engine.instances.starting import start_process

        if require_rule("On Submit Manage Holiday Pay", "holiday_pay_applies", self):
            start_process("Attendance Lifecycle - v1", self.doctype, self.name)

    def on_trash(self):
        salaries = frappe.get_all(
            "Additional Salary", filters={"ref_doctype": self.doctype, "ref_docname": self.name}, pluck="name"
        )
        for name in salaries:
            frappe.delete_doc("Additional Salary", name, ignore_permissions=True)


def correction_refusal(doc):
    return require_rule("After Insert Set Day Off OT Relief", "correction_refusal", doc, frappe.get_roles())


def mark_single_attendance(emp, att_date, roster_type="Basic"):
    # check if attendance exists
    #  get holiday, employee schedule, shift assignment, employee checkins

    if not frappe.db.exists("Attendance", {
        'employee': emp,
        'attendance_date':att_date,
        'status': ['!=', 'Absent'],
        'roster_type': roster_type,
        'docstatus': ['!=', 2]
        }):
        open_leaves = frappe.db.exists("Leave Application", {
            "employee": emp, "status": "Open", "from_date": ["<=", att_date], "to_date": [">=", att_date]
        })
        if not open_leaves: # continue if no open leaves
            employee = frappe.get_value("Employee", emp, {"name", "holiday_list", "employee_name"}, as_dict=1)
            status = "Absent"
            comment = ""
            # check holiday
            holiday_today = get_holiday_today(att_date)
            employee_schedule = frappe.db.get_value("Employee Schedule", {'employee':emp, 'date':att_date}, ["*"], as_dict=1)
            if employee_schedule:
                if employee_schedule.employee_availability == 'Day Off':
                    status = "Day Off"
                    comment = f"Employee Schedule - {employee_schedule.name}"
                    create_single_attendance_record(
                        frappe._dict({
                        'employee':employee,
                        'attendance_date':att_date,
                        'status':status,
                        'comment':comment
                        })
                    )
                    return

            att_req = frappe.db.get_value("Attendance Request", {"workflow_state": "Approved", 'employee': emp, 'from_date': ['<=', att_date], 'to_date': ['>=', att_date]}, ["reason", "name", "shift"], as_dict=1)
            if att_req:
                status = "Work From Home" if att_req.reason == "Work From Home" else "Present"
                comment = f"Attendance Request - {att_req.name}"

                shift_assignment_name = frappe.db.get_value(
                    "Shift Assignment",
                    {
                        "employee": employee.name,
                        "start_date": att_date,
                        "status": "Active",
                        "docstatus": 1,
                        "shift_type": att_req.shift,
                    },
                    "name",
                )
                shift_assignment = frappe.get_doc("Shift Assignment", shift_assignment_name) if shift_assignment_name else None

                create_single_attendance_record(
                    frappe._dict({
                        'employee':employee,
                        'attendance_date':att_date,
                        'status':status,
                        'comment':comment,
                        "attendance_request": att_req.name,
                        "reference_doctype":"Attendance Request",
                        "reference_docname":att_req.name,
                        "shift_assignment": shift_assignment
                    })
                )
                return

            if holiday_today.get(employee.holiday_list):
                status = "Holiday"
                comment = "Holiday - " +str(holiday_today.get(employee.holiday_list))
                create_single_attendance_record(
                    frappe._dict({
                        'employee':employee,
                        'attendance_date':att_date,
                        'status':status,
                        'comment':comment
                    })
                )
                return
            elif employee_schedule:
                if employee_schedule.employee_availability in ['Working','Client Event', 'On-the-job Training']:
                    # continue to mark attendance if checkin exists
                    mark_for_shift_assignment(employee.name, att_date)
                elif employee_schedule.employee_availability == 'Suspended':
                    status = "Absent"
                    comment = "Employee Schedule - Suspended"
                    create_single_attendance_record(
                        frappe._dict({
                            'employee':employee,
                            'attendance_date':att_date,
                            'status':status,
                            'comment':comment
                        })
                    )
                    return
                

            # # check for shift assignment
            else:
                mark_for_shift_assignment(employee.name, att_date)


def mark_for_shift_assignment(employee, att_date, roster_type='Basic'):
    # att_date may arrive as a str (whitelisted call / patch), a date, a datetime or a
    # pandas Timestamp (mark_bulk_attendance). getdate normalises all of them to a date.
    shift_assignment = frappe.db.get_value("Shift Assignment", {
        'employee':employee,
        'start_date':getdate(att_date),
        'roster_type':roster_type,
        'docstatus':1
        }, ["*"], as_dict=1
    )
    if shift_assignment:
        status = 'Absent'
        comment = 'No checkin records found'
        working_hours = 0
        checkin = ''
        checkout = ''

        _in_checkins = frappe.db.get_list("Employee Checkin", filters={"shift_assignment": shift_assignment.name, 'log_type': 'IN'},
            fields="name, owner, creation, modified, modified_by, docstatus, idx, employee, employee_name, log_type, late_entry, early_exit, time, date, skip_auto_attendance, shift_actual_start, shift_actual_end, shift_assignment, operations_shift, shift_type, shift_permission, actual_time, MIN(time) as time",
            order_by="time ASC", group_by="shift_assignment"
        )
        in_checkins = _in_checkins[0] if _in_checkins else frappe._dict({})
        _out_checkins = frappe.db.get_list("Employee Checkin", filters={"shift_assignment": shift_assignment.name, 'log_type': 'OUT'},
            fields="name, owner, creation, modified, modified_by, docstatus, idx, employee, employee_name, log_type, late_entry, early_exit, time, date, skip_auto_attendance, shift_actual_start, shift_actual_end, shift_assignment, operations_shift, shift_type, shift_permission, actual_time, MAX(time) as time",
            order_by="time DESC", group_by="shift_assignment"
        )

        out_checkins = _out_checkins[0] if _out_checkins else frappe._dict({})

        early_exit = 0
        # check if checkin and out exists
        if (out_checkins and in_checkins):
            if (out_checkins.time < in_checkins.time):
                early_exit  = not frappe.db.exists("Employee Checkin", {"log_type": "IN", "time": [">", out_checkins.time], "shift_assignment": shift_assignment.name}) if out_checkins.early_exit else 0
                out_checkins = False # The employee checked in, out, in but not out
                
            if out_checkins:
                early_exit = not frappe.db.exists("Employee Checkin", {"log_type": "IN", "time": [">", out_checkins.time], "shift_assignment": shift_assignment.name}) if out_checkins.early_exit else 0


        # start checkin
        if in_checkins:
            if ((in_checkins.time - shift_assignment.start_datetime).total_seconds() / (60*60)) > 4:
                status = 'Absent'
                comment = f" 4 hrs late, checkin in at {in_checkins.time}"
            elif in_checkins and not out_checkins:
                working_hours = ((shift_assignment.end_datetime - in_checkins.time).total_seconds() / (60*60))
                status = 'Present'
                comment = "Checkin but no checkout record found"
                checkin = in_checkins
            elif in_checkins and out_checkins:
                working_hours = ((out_checkins.time - in_checkins.time).total_seconds() / (60*60))
                status = 'Present'
                comment = ""
                checkin = in_checkins
                checkout = out_checkins

        create_single_attendance_record(frappe._dict({
            'status': status,
            'comment': comment,
            'attendance_date': att_date,
            'working_hours': working_hours,
            'checkin': checkin,
            'checkout': checkout,
            'shift_assignment':shift_assignment,
            'employee':frappe.db.get_value("Employee", employee, ["name", "employee_name", "holiday_list"], as_dict=1),
            'roster_type': roster_type,
            "early_exit": early_exit
            })
        )
        # working_hours = (out_time - in_time).total_seconds() / (60 * 60)





def create_single_attendance_record(record):
    if not frappe.db.exists("Attendance", {
    'employee': record.employee.name,
    'attendance_date': record.attendance_date,
    'roster_type': record.roster_type,
    'status': ["IN", ["Present", "On Leave", "Holiday", "Day Off"]],
    'docstatus': ['!=', 2]
        }):
        # clear absent
        frappe.db.delete("Attendance", {
            "employee": record.employee.name,
            "attendance_date": record.attendance_date,
            "roster_type": record.roster_type,
            "status": "Absent",
        })
        frappe.db.commit()
        doc = frappe._dict({})
        doc.doctype = "Attendance"
        doc.employee = record.employee.name
        doc.employee_name = record.employee.employee_name
        doc.status = record.status
        doc.attendance_date = record.attendance_date
        doc.company = record.employee.company
        doc.department = record.employee.department
        doc.working_hours = round(record.working_hours, 2) if record.working_hours else 0
        doc.attendance_request = record.attendance_request if record.attendance_request else ''
        doc.reference_doctype = record.reference_doctype if record.reference_doctype else ''
        doc.reference_docname = record.reference_docname if record.reference_docname else ''
        if record.shift_assignment:
            doc.shift_assignment = record.shift_assignment.name
            doc.shift = record.shift_assignment.shift_type
            doc.operations_shift = record.shift_assignment.shift
            doc.site = record.shift_assignment.site
            if record.shift_assignment.get('client_event'):
                doc.reference_doctype = "Client Event"
                doc.reference_docname = record.shift_assignment.client_event
        if record.checkin:
            if record.checkin.late_entry:doc.late_entry=1
        # check if worked less
        work_duration = 0
        if record.checkin and record.checkout and record.shift_assignment:
            difference = record.shift_assignment.end_datetime - record.shift_assignment.start_datetime
            seconds_in_day = seconds_in_day = 24 * 60 * 60
            work_duration = divmod(difference.days * seconds_in_day + difference.seconds, 60)[0]/60
        doc.roster_type = record.roster_type
        if record.comment:
            doc.comment = record.comment
        doc = frappe.get_doc(doc)
        if doc.working_hours and work_duration:
            if (work_duration/2) > doc.working_hours:
                doc.status = 'Absent'
                doc.comment = f'Late Checkin, {work_duration}hrs late. or early checkout'
        if not doc.working_hours and doc.status=='Present':
            doc.status='Absent'
        if doc.status in ['Work From Home', 'Day Off', 'Holiday']:
            doc.flags.ignore_validate = True
            doc.save()
            doc.db_set('docstatus', 1)
        else:
            doc.submit()
        # updated checkins if exists
        if record.checkin:
            frappe.db.set_value("Employee Checkin", record.checkin.name, 'attendance', doc.name)
        if record.checkout:
            frappe.db.set_value("Employee Checkin", record.checkout.name, 'attendance', doc.name)
        frappe.db.commit()


@frappe.whitelist(methods=["POST"])
def mark_bulk_attendance(employee: str, from_date: str | p_date, to_date: str | p_date):
    frappe.has_permission("Attendance", "create", throw=True)
    date_range = pd.date_range(from_date, to_date)
    for date in date_range:
        mark_single_attendance(employee, date, roster_type="Basic")
        mark_for_shift_assignment(employee, date, roster_type='Over-Time')

    frappe.msgprint(f"Marked Attendance successfully for {employee} between {from_date} and {to_date}")



@frappe.whitelist(methods=["POST"])
def apply_attendance_correction(attendance: str, day_off_ot: int, reason: str):
    """Payroll Operator correction for the Day Off OT setting on a submitted,
    Basic-roster Attendance record.

    Keeps the linked Employee Schedule in sync because the payroll report reads
    day_off_ot from Employee Schedule, not from Attendance.
    """
    doc = frappe.get_doc("Attendance", attendance)
    doc.check_permission("write")

    refusal = correction_refusal(doc)
    if refusal:
        frappe.throw(refusal)

    reason = cstr(reason).strip()
    if not reason:
        frappe.throw(_("Reason for Change is mandatory."))

    day_off_ot = cint(day_off_ot)

    # Track every doctype touched so we can post the same audit trail on each.
    affected = []

    # 1) Attendance itself; a stored reason locks out further corrections.
    doc.db_set({
        "day_off_ot": day_off_ot,
        "custom_correction_reason": reason,
    })
    affected.append(("Attendance", doc.name))

    # 2) Shift Assignment — prefer the one linked on the Attendance, else look up
    # the active Basic-roster assignment for the same employee/date. The Day Off OT
    # flag lives on the "custom_day_off_ot" field for this doctype.
    shift_assignment = doc.shift_assignment
    if not shift_assignment:
        shift_assignment = frappe.db.get_value("Shift Assignment", {
            "employee": doc.employee,
            "start_date": doc.attendance_date,
            "roster_type": doc.roster_type,
            "docstatus": 1,
        }, "name")
    if shift_assignment and frappe.db.exists("Shift Assignment", shift_assignment):
        frappe.db.set_value("Shift Assignment", shift_assignment, "custom_day_off_ot", day_off_ot)
        affected.append(("Shift Assignment", shift_assignment))

    # 3) Employee Schedule — the payroll report reads day_off_ot from here, and the
    # Roster grid colours future days from it, so keep it aligned.
    employee_schedule = frappe.db.get_value("Employee Schedule", {
        "employee": doc.employee,
        "date": doc.attendance_date,
        "roster_type": doc.roster_type,
    }, "name")
    if employee_schedule:
        frappe.db.set_value("Employee Schedule", employee_schedule, "day_off_ot", day_off_ot)
        affected.append(("Employee Schedule", employee_schedule))

    # Post the correction Comment (with the operator's name + reason) and an Info
    # activity-log entry (with the operator's User ID) on every affected doctype.
    _post_correction_trail(affected, reason, day_off_ot)

    return {
        "success": True,
        "day_off_ot": day_off_ot,
        "updated": [dt for dt, _ in affected],
    }


def _post_correction_trail(affected, reason: str, day_off_ot: int):
    """Add an audit trail to each affected document:

    - a "Comment" holding the Reason for Change and the name of the user who
      submitted the correction modal (Acceptance Criterion 2);
    - an "Info" timeline entry recording the User ID of the Payroll Operator who
      made the change (Acceptance Criterion 3).
    """
    user = frappe.session.user
    full_name = get_fullname(user)
    state = _("enabled") if day_off_ot else _("disabled")

    comment_text = _("Attendance Correction by {0}: Day Off OT {1}. Reason for Change: {2}").format(
        full_name, state, reason
    )
    info_text = _("Day Off OT {0} via Attendance Correction by User {1}").format(state, user)

    for doctype, name in affected:
        target = frappe.get_doc(doctype, name)
        target.add_comment("Comment", comment_text)
        target.add_comment("Info", info_text)
