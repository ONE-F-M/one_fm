import pandas as pd
import frappe, erpnext
from frappe import _
from frappe.utils import (
    nowtime, cstr, getdate, get_datetime, cint, add_to_date,
    datetime, today, add_days, now, get_fullname
)
from datetime import date as p_date
from hrms.hr.doctype.attendance.attendance import *
from hrms.hr.utils import  validate_active_employee, get_holidays_for_employee
from one_fm.utils import get_holiday_today
from one_fm.operations.doctype.shift_permission.shift_permission import create_checkin as approve_shift_permission
from frappe.model import table_fields

def get_duplicate_attendance_record(employee, attendance_date, shift, roster_type, name=None):
    overlapping_attendance = frappe.db.get_list("Attendance", filters={
        'employee':employee,
        'attendance_date':attendance_date,
        'shift':shift,
        'roster_type': roster_type,
        'docstatus': 1
    }, fields="*")

    return overlapping_attendance


def get_overlapping_shift_attendance(employee, attendance_date, shift, roster_type, name=None):
	if not shift:
		return {}

	attendance = frappe.qb.DocType("Attendance")
	query = (
		frappe.qb.from_(attendance)
		.select(attendance.name, attendance.shift)
		.where(
			(attendance.employee == employee)
			& (attendance.docstatus < 2)
			& (attendance.attendance_date == attendance_date)
			& (attendance.shift != shift)
            & (attendance.roster_type == roster_type)
		)
	)

	if name:
		query = query.where(attendance.name != name)

	overlapping_attendance = query.run(as_dict=True)

	if overlapping_attendance and has_overlapping_timings(shift, overlapping_attendance[0].shift):
		return overlapping_attendance[0]
	return {}


RELIEF_FLAG_FIELDS = (
    "custom_is_day_off_reliever",
    "custom_is_weekend_reliever",
    "custom_is_annual_leave_reliever",
)


class AttendanceOverride(Attendance):
    def validate(self):
        from erpnext.controllers.status_updater import validate_status

        validate_status(self.status, ["Present", "Absent", "On Leave", "Half Day", "Work From Home", "Day Off", "Holiday", "On Hold", "Client Day Off", "Medical Appointment", "Fingerprint Appointment", "Client Interview"])
        validate_active_employee(self.employee)
        self.validate_attendance_date()
        self.validate_duplicate_record()
        self.validate_overlapping_shift_attendance()
        self.validate_employee_status()
        self.check_leave_record()
        self.validate_working_hours()
        if self.status=='Work From Home':
            self.roster_type='Basic'

    def validate_working_hours(self):
        if self.status in ["Present", "Work From Home"]:
            if not self.working_hours:frappe.throw("Working hours is required.")
            if self.working_hours <= 0:frappe.throw("Working hours must be greater than 0 if status is Present or Work From Home.")

    def after_insert(self):
        self.set_day_off_ot()
        self.set_relief_flags()

    def set_relief_flags(self):
        """Inherit relief flags from this attendance's own Shift Assignment (per roster type)."""
        shift_assignment = self.shift_assignment or frappe.db.get_value("Shift Assignment", {
            "employee": self.employee,
            "start_date": self.attendance_date,
            "roster_type": self.roster_type or "Basic",
            "docstatus": 1
        }, order_by=None)
        if not shift_assignment:
            return
        values = frappe.db.get_value("Shift Assignment", shift_assignment, list(RELIEF_FLAG_FIELDS), as_dict=True) or {}
        flags = {field: 1 for field in RELIEF_FLAG_FIELDS if values.get(field)}
        if flags:
            self.db_set(flags)

    def set_day_off_ot(self):
        if self.shift_assignment:
            day_off_ot = frappe.db.get_value("Employee Schedule", {
                'employee':self.employee,
                'date':self.attendance_date,
                'roster_type':self.roster_type
            }, 'day_off_ot')
            if day_off_ot:
                self.db_set("day_off_ot", day_off_ot)

    def before_save(self):
        if not self.shift_assignment and self.status=='Present':
            shift_assignment = frappe.db.get_value("Shift Assignment", {
                'employee':self.employee,
                'start_date':self.attendance_date,
                'status':'Active',
                'roster_type':'Basic',
                'docstatus':1
            }, ['*'], as_dict=1, order_by=None)
            if shift_assignment:
                self.shift_assignment = shift_assignment.name
                self.shift = shift_assignment.shift_type
                self.operations_shift = shift_assignment.shift
                self.site = shift_assignment.site
        if self.attendance_request and not self.working_hours and not self.status in [
            'Holiday', 'Day Off', 'Absent'
            ]:
            self.working_hours = frappe.db.get_value("Shift Type", self.shift_type, 'duration')

    def validate_update_after_submit(self):
        db_values = frappe.get_doc(self.doctype, self.name).as_dict()

        for key in self.as_dict():
            df = self.meta.get_field(key)
            db_value = db_values.get(key)
            if key in ["status","working_hours"] and "Payroll Operator" in frappe.get_roles():
                df.allow_on_submit = 1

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
        self.update_shift_details_in_attendance()

    def validate_duplicate_record(self):
        duplicate = get_duplicate_attendance_record(
			self.employee, self.attendance_date, self.shift, self.roster_type, self.name
		)
        for d in duplicate:
            if d.roster_type==self.roster_type:
                frappe.throw(
                    _("Attendance for employee {0} is already marked for the date {1}: {2} : {3}").format(
                        frappe.bold(self.employee),
                        frappe.bold(self.attendance_date),
                        get_link_to_form("Attendance", d.name),
                        self.roster_type
                    ),
                    title=_("Duplicate Attendance"),
                    exc=DuplicateAttendanceError,
                )

    def validate_overlapping_shift_attendance(self):
        attendance = get_overlapping_shift_attendance(
			self.employee, self.attendance_date, self.shift, self.roster_type, self.name
		)

        if attendance:
            frappe.throw(
				_("Attendance for employee {0} is already marked for an overlapping shift {1}: {2}").format(
					frappe.bold(self.employee),
					frappe.bold(attendance.shift),
					get_link_to_form("Attendance", attendance.name),
				),
				title=_("Overlapping Shift Attendance"),
				exc=OverlappingShiftAttendanceError,
			)

    def on_trash(self):
        if frappe.db.exists("Additional Salary", {
            'ref_doctype':self.doctype,
            'ref_docname':self.name
            }):
            frappe.get_doc("Additional Salary", {
                'ref_doctype':self.doctype,
                'ref_docname':self.name}).delete()

    def update_shift_details_in_attendance(doc):
        return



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
        # checkin if any open shift permission and approve
        # get_all, not get_list: this is a system lookup and must find the employee's pending
        # Shift Permission whoever triggers the marking (WI-005808 restricts get_list per user).
        shift_permissions = frappe.get_all("Shift Permission", filters={
            'employee':employee,
            'date':att_date,
            'docstatus':0,
            'workflow_state':'Pending'
        })
        if shift_permissions:
            for i in shift_permissions:
                idoc = frappe.get_doc("Shift Permission", i.name)
                approve_shift_permission(idoc)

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



def remark_absent_for_employees(employees, date):
    # mark attendance
    for emp in employees:
        mark_single_attendance(emp, date)

def mark_overtime_attendance(from_date, to_date):
    shift_assignments = frappe.db.get_list("Shift Assignment", filters={
        'start_date':from_date,
        'end_date':to_date,
        'roster_type': 'Over-Time',
        'docstatus':1
    }, fields=["employee"])
    for employee in frappe.db.get_list("Employee", {
        'name': ["IN", [i.employee for i in shift_assignments]],
        'status':'Active'
        }, "name"):
        mark_for_shift_assignment(employee.name, from_date, roster_type='Over-Time')


def remark_attendance(start_date, end_date):
    try:
        shift_assignments = frappe.db.get_list("Shift Assignment", filters={
            'start_date':start_date, 'end_date':end_date},
            fields='name, employee'
        )
        attendances = frappe.db.get_list("Attendance", filters={
            'attendance_date':start_date, 'shift_assignment':['IN', [i.name for i in shift_assignments]],
            'docstatus':1},
            fields='name, employee'
        )
        missing_attendances = [i.employee for i in shift_assignments if not i.employee in [x.employee for x in attendances]]
        for employee in missing_attendances:
            mark_bulk_attendance(employee, start_date, start_date)
    except:
        frappe.log_error(message=frappe.get_traceback(), title='Remark Attendance')


def update_employee_checkin_with_attendance(attendance_dict):
    for k, v in attendance_dict.items():
        for i in v:
            frappe.db.set_value("Employee Checkin", i, 'attendance', k)

def update_day_off_ot(attendances):
    for i in attendances:
        att = frappe.get_doc("Attendance", i)
        if att.shift_assignment:
            try:
                day_off_ot = frappe.db.get_value("Employee Schedule", {
                    'employee':att.employee,
                    'date':att.attendance_date,
                    'roster_type':att.roster_type
                }, 'day_off_ot')
                if day_off_ot:
                    att.db_set("day_off_ot", day_off_ot)
            except:
                frappe.log_error(message=frappe.get_traceback(), title="Attendance Marking OT")


def mark_leave_attendance():
    try:
        date = add_days(getdate(), -1)
        creation = now()

        owner = frappe.session.user
        naming_series = 'HR-ATT-.YYYY.-'
        e_list = []
        query = """
            INSERT INTO `tabAttendance` (`name`, `naming_series`,`employee`, `employee_name`, `status`, `leave_type`, `leave_application`,
            `attendance_date`, `company`, `department`, `roster_type`, `docstatus`, `modified_by`, `owner`,
            `creation`, `modified`, `comment`)
            VALUES

        """
        query_body = """"""

        employees = frappe.db.get_list("Employee", filters={"attendance_by_timesheet": 1, "status":"Active"}, fields="*")
        employee_list = [i.name for i in employees]
        employees_dict = {}
        for i in employees:
            employees_dict[i.employee] = i

        basic_attendances = frappe.db.get_all("Attendance", filters={
            'attendance_date':date,
        }, fields="*")

        basic_attendance_employees = [i.employee for i in basic_attendances if i.employee in employee_list]

        on_leave_employees = frappe.db.sql(f""" SELECT l.* from `tabLeave Application` l
                                WHERE '{date}' BETWEEN l.from_date and l.to_date
                                AND l.status = 'Approved'
                                """, as_dict=1)
        on_leave_employees = [i for i in on_leave_employees if not i.employee in basic_attendance_employees]

        # create On Hold Attendance
        if on_leave_employees:
            for i in on_leave_employees:
                name = f"HR-ATT_{date}_{i.employee}_Basic"
                emp = employees_dict.get(i.employee)
                query_body+= f"""
                    (
                        "{name}", "{naming_series}","{i.employee}", "{i.employee_name}", "On Leave", '{i.leave_type}', '{i.name}',
                        "{date}", "{i.company}", "{i.department}","Basic", {1}, "{owner}",
                        "{owner}", "{creation}", "{creation}", "{i.leave_type}"
                    ),"""
                basic_attendance_employees.append(i.employee)

        if query_body:
                query += query_body[:-1]
                query += f"""
                    ON DUPLICATE KEY UPDATE
                    naming_series = VALUES(naming_series),
                    employee = VALUES(employee),
                    employee_name = VALUES(employee_name),
                    status = VALUES(status),
                    leave_type = VALUES(leave_type),
                    leave_application = VALUES(leave_application),
                    attendance_date = VALUES(attendance_date),
                    company = VALUES(company),
                    department = VALUES(department),
                    roster_type = VALUES(roster_type),
                    docstatus = VALUES(docstatus),
                    modified_by = VALUES(modified_by),
                    modified = VALUES(modified)
                """
                frappe.db.sql(query, values=[], as_dict=1)
                frappe.db.commit()
    except:
        frappe.log_error(message=frappe.get_traceback(), title ='Leave Attendance')

def mark_timesheet_daily_attendance(timesheet_employees,start_date):
    """
        Mark all the employees included in the daily attendance schedule
    """
    try:

        query = """
            INSERT INTO
                `tabAttendance`
                (
                    `name`, `naming_series`,`employee`, `employee_name`, `employment_type`, `working_hours`, `status`,
                    `shift`, `in_time`, `out_time`, `shift_assignment`, `operations_shift`, `site`, `project`,
                    `attendance_date`, `company`, `department`, `late_entry`, `early_exit`, `operations_role`,
                    `post_abbrv`, `roster_type`, `docstatus`, `modified_by`, `owner`, `creation`, `modified`, `comment`
                )
            VALUES
        """
        employees = frappe.get_all("Employee",filters={"name":["IN",timesheet_employees]},fields="*")
        employees_dict = frappe._dict()

        for i in employees:
            employees_dict[i.name] = i
        owner = frappe.session.user
        creation = now()
        naming_series = 'HR-ATT-.YYYY.-'
        query_body = """"""
        for i in timesheet_employees:
            emp = employees_dict.get(i)
            name = f"HR-ATT_{start_date}_{i}_Basic"
            query_body+= f"""
            (
                "{name}", "{naming_series}", "{i}", "{emp.employee_name}", "{emp.employment_type}", 0, "Absent", '{emp.shift}', NULL,
                NULL, "NULL", "NULL", "{emp.site}", "{emp.project}", "{start_date}", "{emp.company}",
                "{emp.department}", 0, 0, "NULL", "NULL", "Basic", {1}, "{owner}",
                "{owner}", "{creation}", "{creation}", "No Timesheet record found"
            ),"""
        if query_body:
            query += query_body[:-1]
            query += f"""
                ON DUPLICATE KEY UPDATE
                naming_series = VALUES(naming_series),
                employee = VALUES(employee),
                employee_name = VALUES(employee_name),
                employment_type = VALUES(employment_type),
                working_hours = VALUES(working_hours),
                status = VALUES(status),
                shift = VALUES(shift),
                in_time = VALUES(in_time),
                out_time = VALUES(out_time),
                shift_assignment = VALUES(shift_assignment),
                operations_shift = VALUES(operations_shift),
                site = VALUES(site),
                project = VALUES(project),
                attendance_date = VALUES(attendance_date),
                company = VALUES(company),
                department = VALUES(department),
                late_entry = VALUES(late_entry),
                early_exit = VALUES(early_exit),
                operations_role = VALUES(operations_role),
                roster_type = VALUES(roster_type),
                docstatus = VALUES(docstatus),
                modified_by = VALUES(modified_by),
                modified = VALUES(modified)
            """
            frappe.db.sql(query, values=[], as_dict=1)
            frappe.db.commit()
    except:
        frappe.log_error(message=frappe.get_traceback(), title ='Timesheet Attendance')


def is_within_correction_window(attendance_date) -> bool:
    """Attendance Correction is allowed through the last day of the month
    following the attendance month (inclusive)."""
    from frappe.utils import add_months, get_last_day

    if not attendance_date:
        return False

    deadline = get_last_day(add_months(getdate(attendance_date), 1))
    return getdate(today()) <= getdate(deadline)


@frappe.whitelist(methods=["POST"])
def apply_attendance_correction(attendance: str, day_off_ot, reason: str):
    """Payroll Operator correction for the Day Off OT setting on a submitted,
    Basic-roster Attendance record.

    Keeps the linked Employee Schedule in sync because the payroll report reads
    day_off_ot from Employee Schedule, not from Attendance.
    """
    # Layer 1: Role restriction
    frappe.only_for("Payroll Operator")

    # Layer 2: Document-level permission
    doc = frappe.get_doc("Attendance", attendance)
    doc.check_permission("write")

    # Layer 3: Business rule guards (defense-in-depth against the client checks)
    if doc.docstatus != 1:
        frappe.throw(_("Attendance Correction is only allowed on submitted Attendance records."))

    if doc.roster_type != "Basic":
        frappe.throw(_("Attendance Correction is only allowed for the Basic roster type."))

    if doc.custom_correction_reason:
        frappe.throw(_("This Attendance has already been corrected."))

    if not is_within_correction_window(doc.attendance_date):
        frappe.throw(_("The correction window for this Attendance has closed."))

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
