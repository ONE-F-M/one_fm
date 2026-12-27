import frappe
import datetime, json
import pandas as pd
from frappe import _
from frappe.utils import getdate, today, cstr, add_to_date, add_days
from frappe.model.workflow import apply_workflow
from frappe.desk.form.assign_to import add as add_assignment, DuplicateToDoError
from frappe.utils import getdate, cstr
from hrms.hr.doctype.shift_request.shift_request import *
from one_fm.utils import (
    workflow_approve_reject, get_approver
)
from one_fm.api.notification import get_employee_user_id, create_mobile_notification_log
from one_fm.operations.doctype.operations_shift.operations_shift import (
    get_supervisor_operations_shifts, resolve_shift_timing
)


class OverlappingShiftError(frappe.ValidationError):
    pass

class ShiftRequestOverride(ShiftRequest):
    def on_submit(self):
        if self.workflow_state != 'Update Request':
            self.db_set("status", self.workflow_state) if self.workflow_state!='Pending Approval' else self.db_set("status", 'Draft')

    def validate_approver(self):
        if not self.is_new() and self.workflow_state == "Approved":
            pass
            # if self.approver != frappe.session.user:
            # frappe.throw(_("Only Approvers can Approve this Request."))

    def on_cancel(self):
        '''
            Method used to override Shift Request on_cancel
        '''
        self.cancel_shift_assignment_of_request()

    def validate_default_shift(self):
        default_shift = frappe.get_value("Employee", self.employee, "default_shift")
        if self.shift_type == default_shift:
            pass


    def cancel_shift_assignment_of_request(self):
        '''
            Method used to cancel Shift Assignment of a Shift Request
            args:
                self: Object of shift request
                submit: Boolean
        '''
        schedule_exists = frappe.db.exists("Employee Schedule",{"employee":self.employee, "date":cstr(getdate()), "employee_availability":"Working"})

        shift_assignment_list = frappe.get_list(
            "Shift Assignment",
            {
                "employee": self.employee,
                "shift_request": self.name,
                "docstatus": 1
            }
        )
        if shift_assignment_list:
            for shift in shift_assignment_list:
                shift_assignment_doc = frappe.get_doc("Shift Assignment", shift["name"])
                shift_assignment_doc.cancel()
                shift_assignment_doc.delete()
        if getdate(self.from_date) <= getdate() <= getdate(self.to_date) and schedule_exists:
            schedule = frappe.get_doc("Employee Schedule",{"employee":self.employee, "date":cstr(getdate())})
            if schedule:
                sa = frappe.get_doc(dict(
                doctype='Shift Assignment',
                start_date = cstr(getdate()),
                employee = schedule.employee,
                employee_name = schedule.employee_name,
                department = schedule.department,
                operations_role = schedule.operations_role,
                shift = schedule.shift,
                site = schedule.site,
                project = schedule.project,
                shift_type = schedule.shift_type,
                roster_type = schedule.roster_type,
                )).insert()
                sa.submit()

def build_shift_preview(doc):
    """Show the approver how timing varies across the requested range (WI-001834).

    One row per date, but only when the range actually contains a day whose Operations
    Shift resolves to something other than the post's default - a request that is all
    default days gets an empty table, and the section is hidden on `depends_on`, so the
    form stays exactly as it is today for the common case.

    The table is also the record of what was approved. Once it is filled, the Shift
    Assignments and Employee Schedules raised on submit read their Shift Type from it
    rather than from the request's single shift_type field, so what the approver saw and
    what gets created are the same thing by construction.
    """
    doc.set("custom_shift_preview", [])

    if not (doc.operations_shift and doc.from_date and doc.to_date):
        return

    operations_shift = frappe.get_cached_doc("Operations Shift", doc.operations_shift)
    if not operations_shift.shift_timing_override_required:
        return

    rows = []
    varies = False

    for date in pd.date_range(start=doc.from_date, end=doc.to_date):
        date = date.date()
        timing = resolve_shift_timing(operations_shift, date)
        if timing.is_override:
            varies = True
        rows.append({
            "date": date,
            "day": date.strftime("%A"),
            "shift_type": timing.shift_type,
        })

    if not varies:
        return

    for row in rows:
        doc.append("custom_shift_preview", row)


def shift_type_on(doc, date):
    """The Shift Type this request resolves to on one date of its range (WI-001834).

    The preview table when it has been filled, the request's own shift_type otherwise -
    so a request over default-only days behaves exactly as it did before.
    """
    for row in doc.get("custom_shift_preview") or []:
        if row.date and getdate(row.date) == getdate(date):
            return row.shift_type or doc.shift_type

    return doc.shift_type


def validate(doc, event=None):
    # ensure status is not pending
    if doc.is_new():
        doc.status = 'Draft'
    if doc.status == 'Pending Approval':
        doc.status == 'Draft'
    if doc.status == 'Draft' and doc.purpose == 'Assign Unrostered Employee':
        if check_for_roster(doc):
            frappe.throw("Employee is already assigned to a shift within this date range.")
    if doc.status == 'Draft' and doc.purpose == 'Replace Existing Assignment':
        if doc.replaced_employee:
            shift_assignemnt_exists = frappe.get_list("Shift Assignment",
                                                      filters=[['employee', '=', doc.replaced_employee],
                                                               ['start_date', 'between', [doc.from_date, doc.to_date]],
                                                               ['roster_type', '=', "Basic"]], fields=['name'])
            if not shift_assignemnt_exists:
                frappe.throw("Employee being replaced does not have existing shift.")
    if doc.status == 'Draft' and doc.purpose == 'Update Existing Assignment':
        shift_assignemnt_exists = frappe.db.exists("Shift Assignment", [
                                                    ["employee", "=", doc.employee],
                                                    ["start_date", "between", [doc.from_date, doc.to_date]],
                                                    ["roster_type", "=", "Basic"]
                                                ])
        if not shift_assignemnt_exists:
            frappe.throw("Employee does not have an existing assignment. Even employees with day off do not have an existing assignment. If you want to assign a shift to an employee with a day off please use Assign Unrostered Employee.")
    build_shift_preview(doc)  # WI-001834: before the assignments below read it
    process_shift_assignment(doc)  # set shift assignment and employee schedule


def shift_request_submit(self):
    if self.workflow_state != 'Update Request':
        self.db_set("status", self.workflow_state) if self.workflow_state != 'Pending Approval' else self.db_set(
            "status", 'Draft')


def validate_default_shift(self):
    default_shift = frappe.get_value("Employee", self.employee, "default_shift")
    if self.shift_type == default_shift:
        pass


def on_update(doc, event):
    if doc.workflow_state in ['Approved', 'Rejected']:
        workflow_approve_reject(doc, [get_employee_user_id(doc.employee)])
        status = _("approved") if doc.workflow_state == 'Approved' else _("rejected")
        create_mobile_notification_log(
            _("Shift Request {0}").format(status),
            _("Your shift request for {0} was {1}.").format(frappe.utils.formatdate(doc.from_date, "d MMM"), status),
            get_employee_user_id(doc.employee),
            doc
        )

    if doc.workflow_state == 'Draft':
        validate_shift_overlap(doc)


def validate_shift_overlap(doc):
    curr_date = getdate()
    shift_assignment = frappe.db.get_list("Shift Assignment", {'employee': doc.employee, 'start_date': doc.from_date,
                                                               "roster_type": "Basic", 'status': 'Active'},
                                          ['shift', 'start_datetime', 'end_datetime'])
    shift_type = frappe.db.get_list("Shift Type", {'name': doc.shift_type}, ['start_time', 'end_time'])

    shift_start_time = datetime.datetime.combine(curr_date, (datetime.datetime.min + shift_type[0].start_time).time())
    if shift_type[0].start_time > shift_type[0].end_time:
        shift_end_time = datetime.datetime.combine(add_to_date(curr_date, days=1),
                                                   (datetime.datetime.min + shift_type[0].end_time).time())
    else:
        shift_end_time = datetime.datetime.combine(curr_date, (datetime.datetime.min + shift_type[0].end_time).time())

    if doc.roster_type == "Over-Time" and shift_assignment:
        if shift_start_time < shift_assignment[0].end_datetime:
            msg = _(
                "Employee {0} already has an Basic Shift {1} that overlaps within this period."
            ).format(
                frappe.bold(doc.employee),
                frappe.bold(shift_assignment[0].shift),
            )
            frappe.throw(msg, title=_("Overlapping Shifts"), exc=OverlappingShiftError)


def shift_request_cancel(self):
    '''
        Method used to override Shift Request on_cancel
    '''
    cancel_shift_assignment_of_request(self)


def on_update_after_submit(doc, method):
    if doc.update_request:
        if doc.workflow_state == 'Update Request':
            doc.db_set("status", 'Draft')
            doc.cancel_shift_assignment_of_request()


def process_shift_assignment(doc, event=None):
    day_off_ot = 1 if doc.purpose == "Day Off Overtime" else 0
    role_abbr = frappe.db.get_value("Operations Role", doc.operations_role, 'post_abbrv')
    shift_worker = frappe.db.get_value("Employee", doc.employee, 'shift_working')
    if doc.workflow_state == 'Approved' and doc.docstatus == 1:
        if  doc.purpose == "Assign Day Off":
            assign_day_off(doc)
        elif  doc.purpose == "Assign Client Day Off":
            assign_client_day_off(doc)
        elif doc.purpose == 'Replace Existing Assignment':
            if doc.roster_type == "Basic" and cstr(doc.from_date) <= cstr(getdate()) <= cstr(doc.to_date):
                shift_assignemnt = frappe.get_list("Shift Assignment", filters=[['employee', '=', doc.employee],
                                                                                ['start_date', 'between',
                                                                                 [doc.from_date, doc.to_date]],
                                                                                ['roster_type', '=', "Basic"]],
                                                   fields=['name'])
                replace_shift_assignment(shift_assignemnt, doc)
                if shift_worker == 1:
                    # check for existing schedule
                    schedule_date_range = [str(i.date()) for i in pd.date_range(start=doc.from_date, end=doc.to_date)]
                    existing_schedules = frappe.db.sql(f""" SELECT name, date FROM `tabEmployee Schedule`
                        WHERE employee="{doc.employee}" AND roster_type="{doc.roster_type}"
                        AND date BETWEEN '{doc.from_date}' AND '{doc.to_date}' """, as_dict=1)
                    if existing_schedules:
                        replace_employee_schedule(doc, existing_schedules, schedule_date_range)

        elif doc.purpose == 'Assign Unrostered Employee':
            schedule_date_range = [str(i.date()) for i in pd.date_range(start=doc.from_date, end=doc.to_date)]
            new_date_range = [i for i in schedule_date_range]

            for date in new_date_range:
                if shift_worker == 1: 
                    day_off_filters = {
                        'date': date, 
                        'employee': doc.employee,
                        'employee_availability': ['in', ['Day Off', 'Client Day Off']]
                    }

                    schedule_name = frappe.db.get_value("Employee Schedule", day_off_filters, "name")

                    if schedule_name:
                        existing_schedule = frappe.get_doc("Employee Schedule", schedule_name)
                        
                        date_shift_type = shift_type_on(doc, date)
                        start_time, end_time = frappe.db.get_value(
                            "Shift Type", 
                            date_shift_type,
                            ['start_time', 'end_time']
                        )
                        
                        end_date = existing_schedule.date
                        if start_time > end_time:
                            end_date = add_days(end_date, 1)
                        
                        update_data = {
                            'shift': doc.operations_shift,
                            'shift_type': date_shift_type,
                            'start_datetime': f"{existing_schedule.date} {start_time}",
                            'end_datetime': f"{end_date} {end_time}",
                            'operations_role': doc.operations_role,
                            'post_abbrv': role_abbr,
                            'employee_availability': 'Working',
                            'roster_type': doc.roster_type,
                            'department': doc.department,
                            'site': doc.site,
                            'reference_doctype': doc.doctype,
                            'reference_docname': doc.name
                        }
                        
                        frappe.db.set_value('Employee Schedule', existing_schedule.name, update_data)
                        
                    else:
                        create_employee_schedule_from_request(doc, date)

                if date == today():
                    shift_assignment = frappe._dict({
                        "company": doc.company,
                        "operations_shift": doc.operations_shift,
                        "roster_type": doc.roster_type,
                        "shift_type": shift_type_on(doc, date),
                        "employee": doc.employee,
                        "from_date": date,
                        "name": doc.name,
                        "check_in_site": doc.check_in_site,
                        "check_out_site": doc.check_out_site,
                        "operations_role": doc.operations_role
                    })
                    create_shift_assignment_from_request(shift_assignment)

        elif day_off_ot:
            validate_day_of_ot(doc)
            shift_assignment = frappe.get_list("Shift Assignment", filters=[['employee', '=', doc.employee],
                                                                                    ['start_date', 'between',
                                                                                     [doc.from_date, doc.to_date]],
                                                                                    ['roster_type', '=', "Basic"]],
                                                       fields=['name'])
            if shift_assignment:
                update_shift_assignment(shift_assignment[0].name, doc,day_off_ot=day_off_ot)
            else:
                create_shift_assignment_from_request(doc,day_off_ot=day_off_ot)

        elif doc.purpose == 'Update Existing Assignment':
            if check_for_roster(doc):
                if doc.roster_type == "Basic" and cstr(doc.from_date) <= cstr(getdate()) <= cstr(doc.to_date):
                    shift_assignemnt = frappe.get_list("Shift Assignment", filters=[['employee', '=', doc.employee],
                                                                                    ['start_date', 'between',
                                                                                     [doc.from_date, doc.to_date]],
                                                                                    ['roster_type', '=', "Basic"]],
                                                       fields=['name'])
                    if shift_assignemnt:
                        update_shift_assignment(shift_assignemnt[0].name, doc)
                if shift_worker == 1:
                    # check for existing schedule
                    schedule_date_range = [str(i.date()) for i in pd.date_range(start=doc.from_date, end=doc.to_date)]
                    found_schedules_date = []
                    existing_schedules = frappe.db.sql(f""" SELECT name, date FROM `tabEmployee Schedule`
                        WHERE employee="{doc.employee}" AND roster_type="{doc.roster_type}"
                        AND date BETWEEN '{doc.from_date}' AND '{doc.to_date}' """, as_dict=1)
                    if existing_schedules:
                        # update existing schedule
                        for es in existing_schedules:
                            start_time, end_time = frappe.db.get_value("Shift Type", doc.shift_type,
                                                                       ['start_time', 'end_time'])
                            end_date = es.date
                            if start_time > end_time:
                                end_date = add_days(end_date, 1)

                            frappe.db.set_value('Employee Schedule', es.name, {
                                'shift': doc.operations_shift,
                                'shift_type': doc.shift_type,
                                'start_datetime': f"{es.date} {start_time}",
                                'end_datetime': f"{end_date} {end_time}",
                                'operations_role': doc.operations_role,
                                'post_abbrv': role_abbr,
                                'employee_availability': 'Working',
                                'roster_type': doc.roster_type,
                                'department': doc.department,
                                'site': doc.site,
                                'reference_doctype': doc.doctype,
                                'reference_docname': doc.name,
                            })
                            found_schedules_date.append(str(es.date))
                    # create new schedule
                    new_date_range = [i for i in schedule_date_range if not i in found_schedules_date]
                    if new_date_range:
                        for date in new_date_range:
                            if frappe.db.exists("Employee Schedule", {'date': date, 'employee': doc.employee,
                                                                      'employee_availability': 'Day Off'}):
                                es = frappe.get_doc("Employee Schedule", {'date': date, 'employee': doc.employee,
                                                                          'employee_availability': 'Day Off'})
                                start_time, end_time = frappe.db.get_value("Shift Type", doc.shift_type,
                                                                           ['start_time', 'end_time'])
                                end_date = es.date
                                if start_time > end_time:
                                    end_date = add_days(end_date, 1)

                                frappe.db.set_value('Employee Schedule', es.name, {
                                    'shift': doc.operations_shift,
                                    'shift_type': doc.shift_type,
                                    'start_datetime': f"{es.date} {start_time}",
                                    'end_datetime': f"{end_date} {end_time}",
                                    'operations_role': doc.operations_role,
                                    'post_abbrv': role_abbr,
                                    'employee_availability': 'Working',
                                    'roster_type': doc.roster_type,
                                    'department': doc.department,
                                    'site': doc.site,
                                    'reference_doctype': doc.doctype,
                                    'reference_docname': doc.name
                                }
                                                    )
                            else:
                                create_employee_schedule_from_request(doc, date)


def validate_day_of_ot(shift_request):
    """Setup all the documents that need to be created and modified because of the
        approval of a shift request"""
    role_abbr = frappe.db.get_value("Operations Role",shift_request.operations_role,'post_abbrv')
    total_shift_request_duration = frappe.utils.date_diff(shift_request.to_date,shift_request.from_date)+1
    existing_schedule = frappe.db.sql(f"""SELECT name,date from `tabEmployee Schedule` where employee = '{shift_request.employee}' and date between '{shift_request.from_date}' and '{shift_request.to_date}' and employee_availability = 'Day Off'  """,as_dict=1)
    if existing_schedule:
        if int(total_shift_request_duration)!=int(len(existing_schedule)):
            existing_dates = [frappe.utils.get_date_str(i.date)  for i in existing_schedule]
            schedule_date_range = [str(i.date()) for i in pd.date_range(start=shift_request.from_date, end=shift_request.to_date)]
            missing_dates = [i for i in schedule_date_range if i not in existing_dates ]
            frappe.throw(f"""Please ensure that an employee schedule for Day Off exists for ALL days in this shift request,
                Please create a Day Off schedule for <b>{', '.join(missing_dates)}</b> """)
        else:
            schedule_date_range = [str(i.date()) for i in pd.date_range(start=shift_request.from_date, end=shift_request.to_date)]
            found_schedules_date = []
            existing_schedules = frappe.db.sql(f""" SELECT name, date FROM `tabEmployee Schedule`
                WHERE employee="{shift_request.employee}" AND roster_type="{shift_request.roster_type}"
                AND date BETWEEN '{shift_request.from_date}' AND '{shift_request.to_date}' """, as_dict=1)
            if existing_schedules:
                # update existing schedule
                for es in existing_schedules:
                    start_time, end_time = frappe.db.get_value("Shift Type", shift_request.shift_type, ['start_time', 'end_time'])
                    end_date = es.date
                    if start_time > end_time:
                        end_date = add_days(end_date, 1)


                    frappe.db.set_value('Employee Schedule', es.name, {
                        'shift':shift_request.operations_shift,
                        'shift_type':shift_request.shift_type,
                        'start_datetime': f"{es.date} {start_time}",
                        'end_datetime': f"{end_date} {end_time}",
                        'operations_role':shift_request.operations_role,
                        'post_abbrv': role_abbr,
                        'employee_availability':'Working',
                        'roster_type':shift_request.roster_type,
                        'department':shift_request.department,
                        'site':shift_request.site,
                        'day_off_ot':1,
                        'reference_doctype': shift_request.doctype,
                        'reference_docname': shift_request.name
                    })
                    found_schedules_date.append(str(es.date))
    else:
        frappe.throw(f"No Day Off set for {shift_request.employee_name} between {shift_request.from_date} and {shift_request.to_date}")

def update_shift_assignment(shift_assignemnt, shift_request,day_off_ot = False):
    assignment_doc = frappe.get_doc('Shift Assignment', shift_assignemnt)
    project = frappe.db.get_value("Operations Shift", {'name': shift_request.operations_shift}, ['project'])
    assignment_doc.db_set("company", shift_request.company)
    assignment_doc.db_set("shift", shift_request.operations_shift)
    assignment_doc.db_set("roster_type", shift_request.roster_type)
    assignment_doc.db_set("shift_type", shift_request.shift_type)
    assignment_doc.db_set("site", shift_request.site)
    assignment_doc.db_set("project", project)
    assignment_doc.db_set("site_location", shift_request.check_in_site)
    assignment_doc.db_set("employee", shift_request.employee)
    assignment_doc.db_set("start_date", shift_request.from_date)
    assignment_doc.db_set("shift_request", shift_request.name)
    assignment_doc.db_set("check_in_site", shift_request.check_in_site)
    assignment_doc.db_set("check_out_site", shift_request.check_out_site)
    shift_type_data = frappe.get_doc("Shift Type", shift_request.shift_type)
    if shift_type_data:
        start_datetime = datetime.datetime.strptime(
            f"{shift_request.from_date} {(datetime.datetime.min + shift_type_data.start_time).time()}",
            '%Y-%m-%d %H:%M:%S')
        if shift_type_data.end_time.total_seconds() < shift_type_data.start_time.total_seconds():
            end_datetime = datetime.datetime.strptime(
                f"{add_days(assignment_doc.start_date, 1)} {(datetime.datetime.min + shift_type_data.end_time).time()}",
                '%Y-%m-%d %H:%M:%S')
        else:
            end_datetime = datetime.datetime.strptime(
                f"{assignment_doc.start_date} {(datetime.datetime.min + shift_type_data.end_time).time()}",
                '%Y-%m-%d %H:%M:%S')

        assignment_doc.db_set("start_datetime", start_datetime)
        assignment_doc.db_set("end_datetime", end_datetime)
    if shift_request.operations_role:
        assignment_doc.db_set("operations_role", shift_request.operations_role)
    if day_off_ot:
        assignment_doc.db_set("custom_day_off_ot" , 1)


def replace_shift_assignment(shift_assignemnt, shift_request):
    '''
        Method used to create Shift Assignment from Shift Request
        args:
            shift_request: Object of shift request
            submit: Boolean
    '''
    project = frappe.db.get_value("Operations Shift", {'name': shift_request.operations_shift}, ['project'])

    #Replace Existing Assignment
    if shift_assignemnt:
        assignment_doc = frappe.get_doc('Shift Assignment', shift_assignemnt[0].name)
        assignment_doc.db_set("company", shift_request.company)
        assignment_doc.db_set("shift", shift_request.operations_shift)
        assignment_doc.db_set("roster_type", shift_request.roster_type)
        assignment_doc.db_set("shift_type", shift_request.shift_type)
        assignment_doc.db_set("site", shift_request.site)
        assignment_doc.db_set("project", project)
        assignment_doc.db_set("site_location", shift_request.check_in_site)
        assignment_doc.db_set("employee", shift_request.employee)
        assignment_doc.db_set("start_date", shift_request.from_date)
        assignment_doc.db_set("shift_request", shift_request.name)
        assignment_doc.db_set("check_in_site", shift_request.check_in_site)
        assignment_doc.db_set("check_out_site", shift_request.check_out_site)
    else:
        assignment_doc = create_shift_assignment_from_request(shift_request)

    replaced_shift_assignment = frappe.get_doc("Shift Assignment", {'employee': shift_request.replaced_employee,
                                                                    'start_date': shift_request.from_date,
                                                                    'roster_type': "Basic"})
    replaced_shift_assignment.db_set("is_replaced", 1)
    replaced_shift_assignment.db_set("replaced_shift_assignment", assignment_doc.name)

    frappe.db.sql("""
        UPDATE `tabEmployee Checkin`
        SET is_replaced = 1
        WHERE shift_assignment = %s
    """, (replaced_shift_assignment.name,))

    shift_type_data = frappe.get_doc("Shift Type", shift_request.shift_type)
    if shift_type_data:
        start_datetime = datetime.datetime.strptime(
            f"{shift_request.from_date} {(datetime.datetime.min + shift_type_data.start_time).time()}",
            '%Y-%m-%d %H:%M:%S')
        if shift_type_data.end_time.total_seconds() < shift_type_data.start_time.total_seconds():
            end_datetime = datetime.datetime.strptime(
                f"{add_days(assignment_doc.start_date, 1)} {(datetime.datetime.min + shift_type_data.end_time).time()}",
                '%Y-%m-%d %H:%M:%S')
        else:
            end_datetime = datetime.datetime.strptime(
                f"{assignment_doc.start_date} {(datetime.datetime.min + shift_type_data.end_time).time()}",
                '%Y-%m-%d %H:%M:%S')

        assignment_doc.db_set("start_datetime", start_datetime)
        assignment_doc.db_set("end_datetime", end_datetime)
    if shift_request.operations_role:
        assignment_doc.db_set("operations_role", shift_request.operations_role)

    #Update Employee Checkin
    frappe.db.sql(f"""UPDATE `tabEmployee Checkin`
        SET is_replaced = 1,
            replaced_employee_checkin = (
                SELECT name
                FROM `tabEmployee Checkin`
                WHERE employee = '{shift_request.replaced_employee}'
                AND shift_assignment = '{replaced_shift_assignment}'
                LIMIT 1
            )
        WHERE shift_assignment = '{replaced_shift_assignment}'
        AND employee = '{shift_request.replaced_employee}';
        """)


def replace_employee_schedule(doc, existing_schedules, schedule_date_range):
    try:
        # replace existing schedule
        for es in existing_schedules:
            role_abbr = frappe.db.get_value("Operations Role", doc.operations_role, 'post_abbrv')
            date_shift_type = shift_type_on(doc, es.date)
            start_time, end_time = frappe.db.get_value("Shift Type", date_shift_type, ['start_time', 'end_time'])
            end_date = es.date
            if start_time > end_time:
                end_date = add_days(end_date, 1)
            frappe.db.set_value('Employee Schedule', es.name, {
                'shift': doc.operations_shift,
                'shift_type': date_shift_type,
                'start_datetime': f"{es.date} {start_time}",
                'end_datetime': f"{end_date} {end_time}",
                'operations_role': doc.operations_role,
                'post_abbrv': role_abbr,
                'employee_availability': 'Working',
                'roster_type': doc.roster_type,
                'department': doc.department,
                'site': doc.site,
                'reference_doctype': doc.doctype,
                'reference_docname': doc.name,
            })

            #Update Existing Employee Schedule
            replaced_employee_schedule = frappe.get_doc("Employee Schedule",
                                                        {'employee': doc.replaced_employee, 'date': es.date}, ['name'])
            replaced_employee_schedule.db_set("is_replaced", 1)
            replaced_employee_schedule.db_set("replaced_employee_schedule", es.name)
    except Exception as e:
        frappe.throw(_("Error Replacing Employee Schedule"))
        frappe.log_error(message=frappe.get_traceback(), title="Error Replacing Employee Schedule")


def create_shift_assignment_from_request(shift_request, submit=True,day_off_ot = False):
    '''
        Method used to create Shift Assignment from Shift Request
        args:
            shift_request: Object of shift request
            submit: Boolean
    '''
    assignment_doc = frappe.new_doc("Shift Assignment")
    assignment_doc.company = shift_request.company
    assignment_doc.shift = shift_request.operations_shift
    assignment_doc.roster_type = shift_request.roster_type
    # WI-001834: one assignment covers one date (start_date, no end_date), so it takes that
    # date's Shift Type off the preview rather than the request's single field.
    assignment_doc.shift_type = shift_type_on(shift_request, shift_request.from_date)
    assignment_doc.employee = shift_request.employee
    assignment_doc.start_date = shift_request.from_date
    assignment_doc.shift_request = shift_request.name
    assignment_doc.check_in_site = shift_request.check_in_site
    assignment_doc.check_out_site = shift_request.check_out_site
    assignment_doc.custom_day_off_ot = 1 if day_off_ot else 0
    if day_off_ot:
        assignment_doc.flags.ignore_validate = True
    if shift_request.operations_role:
        assignment_doc.operations_role = shift_request.operations_role

    assignment_doc.insert()
    if submit:
        assignment_doc.submit()
    frappe.db.commit()
    return assignment_doc



def create_employee_schedule_from_request(doc, date):
    schedule = frappe.new_doc("Employee Schedule")
    schedule.employee = doc.employee
    schedule.date = date
    schedule.shift = doc.operations_shift
    schedule.shift_type = shift_type_on(doc, date)
    schedule.operations_role = doc.operations_role
    # schedule.post_abbrv = frappe.db.get_value("Operations Role", doc.operations_role, 'post_abbrv')
    schedule.employee_availability = 'Working'
    schedule.roster_type = doc.roster_type
    schedule.department = doc.department
    schedule.site = doc.site
    schedule.reference_doctype = doc.doctype
    schedule.reference_docname = doc.name
    schedule.save(ignore_permissions=True)


def assign_day_off(shift_request):
    current_user = frappe.session.user
    frappe.set_user("Administrator")
    # Every day of the request, not only from_date: a multi-day Day Off used to leave the later days' assignments active
    shift_assignment = frappe.get_all('Shift Assignment',
                                       {'employee': shift_request.employee,
                                        'start_date': ['between', [shift_request.from_date, shift_request.to_date]],
                                        'roster_type': "Basic"},
                                       ['name', "start_date"])
    past_shift_assignments = {}
    if shift_assignment:
        for s in shift_assignment:
            if s.start_date >= getdate():
                frappe.db.delete("Employee Checkin", {"employee": shift_request.employee, "shift_assignment": s.name, "roster_type": "Basic"})
                frappe.db.delete("Shift Assignment", {"name": s.name})
            else:
                # Past days keep their assignment and punches; their attendance is handled by mark_past_day_off_attendance
                past_shift_assignments[getdate(s.start_date)] = s.name

    # Fetch employee's project allocation
    employee_project = frappe.db.get_value("Employee", shift_request.employee, "project")

    employee_schedule = frappe.get_list('Employee Schedule', {'employee': shift_request.employee, 'roster_type': "Basic",'date': ["between", (
    shift_request.from_date, shift_request.to_date)]}, ['name'])
    if employee_schedule:
        for es in employee_schedule:
            schedule = frappe.get_doc("Employee Schedule", es.name)
            schedule.reference_doctype = "Shift Request"
            schedule.reference_docname = shift_request.name
            schedule.employee_availability = 'Day Off'
            if employee_project:
                schedule.project = employee_project
            schedule.save(ignore_permissions=True)
    else:
        start_date = getdate(shift_request.from_date)
        end_date = getdate(shift_request.to_date)
        delta = datetime.timedelta(days=1)
        while start_date <= end_date:
            schedule = frappe.new_doc("Employee Schedule")
            schedule.employee = shift_request.employee
            schedule.date = start_date
            schedule.reference_doctype = "Shift Request"
            schedule.reference_docname = shift_request.name
            schedule.employee_availability = 'Day Off'
            if employee_project:
                schedule.project = employee_project
            schedule.save(ignore_permissions=True)
            start_date += delta
    mark_past_day_off_attendance(shift_request, past_shift_assignments)
    frappe.set_user(current_user)
    frappe.db.commit()


def mark_past_day_off_attendance(shift_request, past_shift_assignments):
    """Mark Day Off attendance for the days of an Assign Day Off request that have already passed.

    A Shift Assignment for a past day is kept (it may carry history), so without this the hourly attendance
    job finds it with no check-in and marks the day Absent, and the Attendance Check job then skips the
    employee because the schedule now says Day Off, so nobody reviews it.

    For each past day:
    - left alone when payroll for the day is already submitted, or when an Attendance Check exists for it
      (the supervisor settles that day through the check, which accepts Day Off once this request is approved);
    - a submitted Absent is switched to Day Off, with a timeline comment as the audit trail;
    - a missing Attendance is created as Day Off and linked to the leftover assignment, so the attendance job
      sees the day as already marked. Like the scheduled Day Off marking, it skips the holiday pay hook.
    Errors are logged per day and never block the Shift Request approval.
    """
    current_date = getdate()
    day = getdate(shift_request.from_date)
    end_date = getdate(shift_request.to_date)
    employee = None
    while day <= end_date and day < current_date:
        frappe.db.savepoint("past_day_off_attendance")
        try:
            if not _day_settled_elsewhere(shift_request.employee, day):
                if not employee:
                    employee = frappe.db.get_value(
                        "Employee", shift_request.employee,
                        ["employee_name", "company", "department"], as_dict=True,
                    )
                _mark_day_off_attendance(shift_request, employee, day, past_shift_assignments.get(day))
        except Exception:
            frappe.db.rollback(save_point="past_day_off_attendance")
            frappe.log_error(
                title=_("Day Off attendance not marked for Shift Request {0}").format(shift_request.name),
                message=frappe.get_traceback(),
            )
        day = add_days(day, 1)


def _day_settled_elsewhere(employee, day):
    """True when the day must not be changed from here: payroll already submitted, or an Attendance Check owns it."""
    if frappe.db.exists("Salary Slip", {
        "employee": employee, "start_date": ["<=", day], "end_date": [">=", day], "docstatus": 1,
    }):
        return True
    return bool(frappe.db.exists("Attendance Check", {
        "employee": employee, "date": day, "roster_type": "Basic", "docstatus": ["<", 2],
    }))


def _mark_day_off_attendance(shift_request, employee, day, shift_assignment):
    comment = _("Day Off from Shift Request {0}").format(shift_request.name)
    attendance = frappe.db.get_value(
        "Attendance",
        {"employee": shift_request.employee, "attendance_date": day, "roster_type": "Basic", "docstatus": ["<", 2]},
        ["name", "status", "docstatus"],
        as_dict=True,
    )
    if attendance:
        if attendance.status == "Absent" and attendance.docstatus == 1:
            frappe.db.set_value("Attendance", attendance.name, {
                "status": "Day Off",
                "working_hours": 0,
                "day_off_ot": 0,
                "reference_doctype": "Shift Request",
                "reference_docname": shift_request.name,
                "comment": comment,
            })
            frappe.get_doc("Attendance", attendance.name).add_comment(
                "Comment", _("Status changed from Absent to Day Off by the approved Shift Request {0}.").format(shift_request.name)
            )
        return

    attendance = frappe.get_doc({
        "doctype": "Attendance",
        "employee": shift_request.employee,
        "employee_name": employee.employee_name,
        "company": employee.company,
        "department": employee.department,
        "attendance_date": day,
        "status": "Day Off",
        "roster_type": "Basic",
        "working_hours": 0,
        "shift_assignment": shift_assignment,
        "reference_doctype": "Shift Request",
        "reference_docname": shift_request.name,
        "comment": comment,
    })
    # The scheduled Day Off marking submits without the on_submit hooks, so a Day Off never earns holiday pay
    attendance.flags.skip_holiday_attendance = True
    attendance.insert(ignore_permissions=True)
    attendance.submit()
    # after_insert copies day_off_ot from the schedule through the linked assignment; a Day Off is never OT
    if attendance.day_off_ot:
        attendance.db_set("day_off_ot", 0)

def assign_client_day_off(shift_request):
    shift_assignment = frappe.get_list('Shift Assignment',{'employee': shift_request.employee, 'start_date': shift_request.from_date},['name', "start_date"])
    if shift_assignment:
        for s in shift_assignment:
            frappe.db.sql("""DELETE FROM `tabEmployee Checkin` WHERE employee=%s AND shift_assignment=%s""",(shift_request.employee, s.name))
            if s.start_date >= getdate():
                frappe.db.sql("""DELETE from `tabShift Assignment` WHERE name=%s""", (s.name,))

    # Fetch employee's project allocation
    employee_project = frappe.db.get_value("Employee", shift_request.employee, "project")

    employee_schedule = frappe.get_list('Employee Schedule', {'employee': shift_request.employee,'date': ["between", (shift_request.from_date, shift_request.to_date)]}, ['name', 'roster_type'])
    if employee_schedule:
        for es in employee_schedule:
            if es.roster_type == "Basic":
                schedule = frappe.get_doc("Employee Schedule", es.name)
                schedule.employee_availability = 'Client Day Off'
                if employee_project:
                    schedule.project = employee_project
                schedule.save(ignore_permissions=True)
            else:
                frappe.delete_doc("Employee Schedule", es.name)
    else:
        start_date = getdate(shift_request.from_date)
        end_date = getdate(shift_request.to_date)
        delta = datetime.timedelta(days=1)
        while start_date <= end_date:
            schedule = frappe.new_doc("Employee Schedule")
            schedule.employee = shift_request.employee
            schedule.date = start_date
            schedule.employee_availability = 'Client Day Off'
            if employee_project:
                schedule.project = employee_project
            schedule.save(ignore_permissions=True)
            start_date += delta
    frappe.db.commit()


def cancel_shift_assignment_of_request(shift_request):
    '''
        Method used to cancel Shift Assignment of a Shift Request
        args:
            shift_request: Object of shift request
            submit: Boolean
    '''
    schedule_exists = frappe.db.exists("Employee Schedule",
                                       {"employee": shift_request.employee, "date": cstr(getdate()),
                                        "employee_availability": "Working"})

    shift_assignment_list = frappe.get_list(
        "Shift Assignment",
        {
            "employee": shift_request.employee,
            "shift_request": shift_request.name,
            "docstatus": 1
        }
    )
    if shift_assignment_list:
        for shift in shift_assignment_list:
            shift_assignment_doc = frappe.get_doc("Shift Assignment", shift["name"])
            shift_assignment_doc.cancel()
            shift_assignment_doc.delete()
    if shift_request.from_date <= getdate() <= shift_request.to_date and schedule_exists:
        schedule = frappe.get_doc("Employee Schedule", {"employee": shift_request.employee, "date": cstr(getdate())})
        if schedule:
            sa = frappe.get_doc(dict(
                doctype='Shift Assignment',
                start_date=cstr(getdate()),
                employee=schedule.employee,
                employee_name=schedule.employee_name,
                department=schedule.department,
                operations_role=schedule.operations_role,
                shift=schedule.shift,
                site=schedule.site,
                project=schedule.project,
                shift_type=schedule.shift_type,
                roster_type=schedule.roster_type,
            )).insert()
            sa.submit()


def validate_approver(self):
    shift, department = frappe.get_value("Employee", self.employee, ["shift", "department"])

    approvers = frappe.db.sql(
        """select approver from `tabDepartment Approver` where parent= %s and parentfield = 'shift_request_approver'""",
        (department),
    )

    approvers = [approver[0] for approver in approvers]

    if frappe.db.exists("Employee", self.employee, ["reports_to"]):
        report_to = frappe.get_value("Employee", self.employee, ["reports_to"])
        approvers.append(frappe.get_value("Employee", report_to, "user_id"))

    if shift:
        shift_supervisor = frappe.get_value("Operations Shift", shift, "supervisor")
        approvers.append(frappe.get_value("Employee", shift_supervisor, "user_id"))

    if self.approver not in approvers:
        frappe.throw(_("Only Approvers can Approve this Request."))


@frappe.whitelist()
def fetch_approver(doc):
    doc = frappe._dict(json.loads(doc))
    employee_user_id = get_employee_user_id(doc.employee)
    approver = get_approver(doc.employee)
    approver_user_id = get_employee_user_id(approver)
    other_approvers = []
    if doc.department == "Operations - ONEFM":
        other_approvers =[user.approver for user in frappe.get_all("Department Approver", filters={"parent": doc.department, "parentfield": "shift_request_approver"}, fields=["approver"]) if user.approver != employee_user_id and user.approver != approver_user_id]

    if approver_user_id:
        return [approver_user_id] + other_approvers



def fill_to_date(doc, method):
    if not doc.to_date:
        doc.to_date = doc.from_date


def validate_from_date(doc, method):
    if getdate(today()) > getdate(doc.from_date):
        attendance_manager = get_employee_user_id(frappe.db.get_single_value("ONEFM General Setting", "attendance_manager"))
        if frappe.session.user == attendance_manager:
            return

        if doc.purpose not in {'Assign Day Off', "Assign Client Day Off"}:
            message = "Please note that Shift Requests cannot be created for a past date." if doc.is_new() else "Please note that Shift Requests cannot be updated to a past date."
            frappe.throw(
                _(message),
                title=_("Invalid Start Date"),
            )


@frappe.whitelist()
def update_request(shift_request, from_date, to_date):
    from_date = getdate(from_date)
    to_date = getdate(to_date)
    if getdate(today()) > from_date:
        frappe.throw(
            _("Please note that Shift Requests cannot be updated to a past date."),
            title=_("Invalid Start Date"),
        )
    if from_date > to_date:
        frappe.throw('To Date cannot be before From Date.')
    shift_request_obj = frappe.get_doc('Shift Request', shift_request)
    shift_request_obj.db_set("from_date", from_date)
    shift_request_obj.db_set("to_date", to_date)
    shift_request_obj.db_set("update_request", True)
    shift_request_obj.db_set("status", 'Draft')
    apply_workflow(shift_request_obj, "Update Request")


def _get_employee_from_user(user):
    employee_docname = frappe.db.get_value("Employee", {"user_id": user})
    return employee_docname if employee_docname else None


def get_manager(doctype, employee):
    """Return the instances of the doctype where the employee is the supervisor

    Args:
        doctype : Valid Doctype
        employee (_type_): Valid Employee ID

    Returns:
        _type_: _description_
    """
    if doctype == "Operations Shift":
        return get_supervisor_operations_shifts(employee)

    else:
        field_map = {"Project": "project_manager", "Operations Site": "site_supervisor"}
        if doctype in field_map:
            values = frappe.get_all(doctype, {field_map[doctype]:employee},['name'])
            if values:
                return [i.name for i in values]


@frappe.whitelist()
def fetch_employee_details(employee):
    emp_data = frappe.get_all("Employee", {'name': employee},
                              ['employee_name', 'company', 'shift', 'site', 'project', 'default_shift', 'department'])
    return emp_data[0] if emp_data else []


@frappe.whitelist()
def get_employees(doctype, txt, searchfield, start, page_len, filters):
    """
    Return the full list of employees if current user has a HR role or Included in the Employee Master Table.
    else, it returns the full list of employees assigned to the Operations shifts,sites or projects where this user is set

    """

    is_master = False
    default_user_roles = None
    employee_master_roles = frappe.get_all("ONEFM Document Access Roles Detail",
                                           {'parent': "ONEFM General Setting", 'parentfield': "employee_master_role"},
                                           ['role'])
    user_roles = frappe.get_roles(frappe.session.user) or []
    default_user_roles = [i.role for i in employee_master_roles] if employee_master_roles else ['HR Manager', "HR User"]
    #if user has any default hr role
    if [role for role in user_roles if role in default_user_roles]:
        is_master = True
    if is_master:
        #If the user has not typed anything on the employee field
        if not txt:
            employees = frappe.db.sql(
                "Select name,employee_name,employee_id from `tabEmployee` where status = 'Active' ")
            return employees
        else:
            #If the user has  typed anything on the employee field
            employees = frappe.db.sql(
                f"Select name,employee_name,employee_id from `tabEmployee` where status = 'Active' and name like '%{txt}%' or employee_name like '%{txt}%' or employee_id like '%{txt}%'   ")
            return employees

    else:
        allowed_employees = []
        user = frappe.session.user
        if user != "Administrator":
            employee_id = _get_employee_from_user(user)
            if employee_id:
                employee_base_query = f"""
                        SELECT name,employee_name,employee_id from `tabEmployee` where status = "Active"
                """
                cond_str = ""
                query = None
                allowed_employees.append(employee_id)
                #get all reports to
                reports_to = frappe.get_all("Employee", {'reports_to': employee_id, 'status': "Active"}, 'name')
                if reports_to:
                    allowed_employees += [i.name for i in reports_to]
                #get all employees in  project,shift and site
                if allowed_employees:
                    cond_str = f" and name in  {tuple(allowed_employees)}" if len(
                        allowed_employees) > 1 else f" and name = '{allowed_employees[0]}'"
                    if txt:
                        cond_str += f" and (name like '%{txt}%' or employee_name like '%{txt}%' or employee_id like '%{txt}%')  "
                    query = employee_base_query + cond_str
                shifts = get_manager('Operations Shift', employee_id)
                if shifts:
                    cond_str = f" and shift in {tuple(shifts)}" if len(shifts) > 1 else f" and shift = '{shifts[0]}'"
                    if txt:
                        cond_str += f" and (name like '%{txt}%' or employee_name like '%{txt}%' or employee_id like '%{txt}%')  "
                    query += f""" UNION SELECT name,employee_name,employee_id from `tabEmployee` where status = "Active"  {cond_str} """
                sites = get_manager('Operations Site', employee_id)
                if sites:
                    cond_str = f" and site in {tuple(sites)}" if len(sites) > 1 else f" and site = '{sites[0]}'"
                    if txt:
                        cond_str += f" and (name like '%{txt}%' or employee_name like '%{txt}%' or employee_id like '%{txt}%')  "
                    query += f""" UNION SELECT name,employee_name,employee_id from `tabEmployee` where status = "Active"  {cond_str} """
                project = get_manager('Project', employee_id)
                if project:
                    cond_str = f" and project in {tuple(project)}" if len(
                        project) > 1 else f" and project = '{project[0]}'"
                    if txt:
                        cond_str += f" and (name like '%{txt}%' or employee_name like '%{txt}%' or employee_id like '%{txt}%')  "
                    query += f""" UNION SELECT name,employee_name,employee_id from `tabEmployee` where status = "Active"  {cond_str} """
                #Check if employee is set in operations shift, operations site or project

                return frappe.db.sql(query)


            else:
                return ()
        else:
            if not txt:
                return frappe.db.sql(
                    "Select name,employee_name,employee_id from `tabEmployee` where status = 'Active' ")
            else:
                return frappe.db.sql("Select name,employee_name,employee_id from `tabEmployee` where status = 'Active' and name \
                    like '%{txt}%' or employee_name like '%{txt}%' \or employee_id like '%{txt}%'  ")


def check_for_roster(doc):
    to_date = getdate(doc.to_date) if doc.to_date else getdate()
    date_range = [str(i.date()) for i in pd.date_range(start=doc.from_date, end=to_date)]

    if not date_range:
        return False

    # Fetch all relevant 'Working' schedules for the employee
    emp_schedules = frappe.db.get_all(
        "Employee Schedule",
        filters={
            'employee': doc.employee,
            'employee_availability': 'Working',
            'date': ['in', date_range]
        },
        fields=["date"]
    )
    scheduled_dates = {str(es["date"]) for es in emp_schedules}

    # Fetch all relevant shift assignments (docstatus = 1)
    shift_assignments = frappe.db.get_all(
        "Shift Assignment",
        filters={
            'employee': doc.employee,
            'docstatus': 1,
            'start_date': ['in', date_range]
        },
        fields=["start_date"]
    )
    assigned_dates = {str(sa["start_date"]) for sa in shift_assignments}

    deletable_dates = scheduled_dates - assigned_dates

    if assigned_dates & scheduled_dates:
        return True

    if deletable_dates:
        frappe.db.sql(
            f'''
            DELETE FROM `tabEmployee Schedule`
            WHERE employee = %s
            AND employee_availability = 'Working'
            AND date IN ({', '.join(['%s'] * len(deletable_dates))})
            ''',
            (doc.employee, *deletable_dates)
        )

    return False


@frappe.whitelist()
def get_operations_role(doctype, txt, searchfield, start, page_len, filters):
    shift = filters.get('operations_shift')
    operations_roles = frappe.db.sql("""
        SELECT DISTINCT name
        FROM `tabOperations Role`
        WHERE shift="{shift}"
    """.format(shift=shift))
    return operations_roles


def has_overlap(shift1, shift2):
    shift1 = frappe.get_doc("Shift Type", shift1)
    shift2 = frappe.get_doc("Shift Type", shift2)
    if shift1.end_time <= shift2.start_time or shift1.start_time >= shift2.end_time:
        return True  #No Overlap
    else:
        return False  #Overlap


def daterange(start_date, end_date):
    start_date = datetime.datetime.strptime(start_date, '%Y-%m-%d')
    end_date = datetime.datetime.strptime(end_date, '%Y-%m-%d')
    for n in range(int((end_date - start_date).days)):
        yield start_date + datetime.timedelta(n)