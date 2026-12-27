# Copyright (c) 2023, ONE FM and contributors
# For license information, please see license.txt

import frappe
from frappe.query_builder.functions import Count
from frappe.utils import getdate
from datetime import timedelta, date

def execute(filters=None):
    columns, data = [], []
    columns = get_columns(filters)
    data = fetch_data(filters)
    return columns, data

def fetch_data(filters):
    datapack = []

    column_dates = get_date_range(getdate(filters.get('from_date')),getdate(filters.get('to_date')),as_dict=1)
    for column_date in column_dates:
        datapack=update_data(column_date, column_dates[column_date], datapack)

    return datapack


def update_data(cur_date, column_date_field, datapack):
    # Set total attendance check in the day, row 1
    set_day_total_attendance_check(cur_date, column_date_field, datapack)

    # Set total basic roster-type attendance check in the day, row 2
    set_day_total_basic_attendance_check(cur_date, column_date_field, datapack)

    # Set total over-time roster-type attendance check in the day, row 3
    set_day_total_overtime_attendance_check(cur_date, column_date_field, datapack)

    # Set total pending approval attendance check in the day, row 4
    set_day_total_pending_approval_acheck(cur_date, column_date_field, datapack)

    # Set total approved attendance check in the day, row 5
    set_day_total_approved_attendance_check(cur_date, column_date_field, datapack)

    # Set attendance status count for the day, starts from row 6
    datapack, row_index = set_attendance_status_day_count(cur_date, column_date_field, datapack)

    # Set Justification details of attendance check for the day
    set_justification_details(cur_date, column_date_field, datapack, row_index)

    # Set Action details of attendance check for the day (Story 6)
    set_action_details(cur_date, column_date_field, datapack)

    return datapack

def set_day_total_attendance_check(cur_date, column_date_field, datapack):
    # Get total attendance check in the day
    total_attendance_check = frappe.db.count('Attendance Check', {'date':cur_date, 'docstatus': ['<', 2]})
    if len(datapack) == 0:
        # Add new row Total and  column value to the report
        datapack.append({'justification_value': 'Cumulative Total', column_date_field: total_attendance_check})
    else:
        # Add cloumn value to the row in the report
        datapack[0].update({column_date_field: total_attendance_check})

    return datapack

def set_day_total_basic_attendance_check(cur_date, column_date_field, datapack):
    # Get total attendance check in the day for basic roster type

    total_basic_attendance_check = frappe.db.count('Attendance Check', {'date':cur_date, 'docstatus': ['<', 2], "roster_type": "Basic"})
    if len(datapack) == 1:
        # Add new row Total for Basic Roster types  and column value to the report
        datapack.append({'justification_value': 'Total (Basic)', column_date_field: total_basic_attendance_check})
    else:
        # Add column value to the row in the report
        datapack[1].update({column_date_field: total_basic_attendance_check})

    return datapack

def set_day_total_overtime_attendance_check(cur_date, column_date_field, datapack):
    # Get total attendance check in the day for overtime roster-type
    total_attendance_check = frappe.db.count('Attendance Check', {'date':cur_date, 'docstatus': ['<', 2],  "roster_type": "Over-Time"})
    if len(datapack) == 2:
        # Add new row Total for Over-time Roster types and column value to the report
        datapack.append({'justification_value': 'Total (Overtime)', column_date_field: total_attendance_check})
    else:
        # Add column value to the row in the report
        datapack[2].update({column_date_field: total_attendance_check})

    return datapack

def set_day_total_pending_approval_acheck(cur_date, column_date_field, datapack):
    pending_apporval = frappe.db.count('Attendance Check', {'date':cur_date, 'docstatus': ['<', 2], 'workflow_state': 'Pending Approval'})
    if len(datapack) == 3:
        # Add new row Pending Approval and column value to the report
        datapack.append({'justification_value': 'Pending Approval', column_date_field: pending_apporval})
    else:

        # Add cloumn value to the row in the report
        datapack[3].update({column_date_field: pending_apporval})

    return datapack

def set_day_total_approved_attendance_check(cur_date, column_date_field, datapack):
    total_approved = frappe.db.count('Attendance Check', {'date':cur_date, 'docstatus': 1, 'workflow_state': 'Approved'})
    if len(datapack) == 4:
        # Add new row Total Approved and column value to the report
        datapack.append({'justification_value': 'Total Approved', column_date_field: total_approved})
    else:
        # Add cloumn value to the row in the report
        datapack[4].update({column_date_field: total_approved})

    return datapack

def set_attendance_status_day_count(cur_date, column_date_field, datapack):
    #Get the attendance status counts for the date
    Check = frappe.qb.DocType("Attendance Check")
    attendance_status_counts = (
        frappe.qb.from_(Check)
        .select(Check.attendance_status, Count(Check.attendance_status).as_("count_attendance_status"))
        .where(Check.docstatus == 1)
        .where(Check.date == cur_date)
        .where(Check.workflow_state == "Approved")
        .groupby(Check.attendance_status)
    ).run(as_dict=True)
    status_count_data = {item['attendance_status']: item['count_attendance_status'] for item in attendance_status_counts}

    # Get attendance status options from the doctype definition of Attendance Check
    attendance_status_options = frappe.get_meta("Attendance Check").get_options("attendance_status").split('\n')
    # Remove first empty option
    attendance_status_options.pop(0)

    # Attendance status count adds from 6th row(index will be 5)
    row_index = 5
    for attendance_status in attendance_status_options:
        # Set total attendance_status of attendance check in the day
        attendance_status_count = status_count_data[attendance_status] if attendance_status in status_count_data else 0
        if len(datapack) == row_index:
            # Add new status row to the report
            datapack.append({'justification_value': attendance_status})
        # Add cloumn value to the row in the report
        datapack[row_index].update({column_date_field: attendance_status_count})
        row_index += 1

    return datapack, row_index

def set_justification_details(cur_date, column_date_field, datapack, row_index):
    # Get justification options from the doctype definition of Attendance Check
    justifications = frappe.get_meta("Attendance Check").get_options("justification").split('\n')
    # Remove first empty option
    justifications.pop(0)

    #Get the attendance checks for the date
    Check = frappe.qb.DocType("Attendance Check")
    attendance_checks = (
        frappe.qb.from_(Check)
        .select(Check.justification, Count(Check.justification).as_("count_justification"))
        .where(Check.docstatus == 1)
        .where(Check.justification != "")
        .where(Check.date == cur_date)
        .where(Check.workflow_state == "Approved")
        .groupby(Check.justification)
    ).run(as_dict=True)

    for justification in justifications:
        if len(datapack) == row_index:
            datapack.append({'justification_value': justification})

        justification_day_count = 0

        for attendance_check in attendance_checks:
            if attendance_check.justification == justification:
                justification_day_count = attendance_check.count_justification

        datapack[row_index].update({column_date_field: justification_day_count})
        row_index += 1

    return datapack


def set_action_details(cur_date, column_date_field, datapack):
    """Story 6: Add Action option rows to the report.

    Action rows appear after justification rows in a fixed order.
    Records without an action field (non-Present statuses) are counted under "No Action Required".
    The sum of all action rows must equal the Cumulative Total.
    """
    # Fixed order of action rows as specified in the acceptance criteria
    action_options = [
        "Issue a New Mobile",
        "Penalize the Supervisor",
        "Penalize the Employee",
        "Employee must correct app settings",
        "Employee must check in at correct place",
        "Raise Ticket to Helpdesk",
        "No Action Required",
    ]

    # Get action counts for the date (all Attendance Checks, not just approved)
    Check = frappe.qb.DocType("Attendance Check")
    action_counts = (
        frappe.qb.from_(Check)
        .select(Check.action, Count("*").as_("action_count"))
        .where(Check.date == cur_date)
        .where(Check.docstatus < 2)
        .groupby(Check.action)
    ).run(as_dict=True)
    action_count_map = {}
    for row in action_counts:
        action = row.action or "No Action Required"
        action_count_map[action] = action_count_map.get(action, 0) + row.action_count

    for action_option in action_options:
        count = action_count_map.get(action_option, 0)

        # Find existing row or create new one
        existing_row = None
        for row in datapack:
            if row.get("justification_value") == action_option:
                existing_row = row
                break

        if existing_row:
            existing_row.update({column_date_field: count})
        else:
            datapack.append({"justification_value": action_option, column_date_field: count})


def get_columns(filters):
    if getdate(filters.get('from_date')) > getdate(filters.get('to_date')):
        frappe.throw("From date cannot be after To Date")
    columns = [{
            "label": " ",
            "fieldname": 'justification_value',
            "fieldtype": "Data",
            "width": 300,
        }]
    daterange = get_date_range(getdate(filters.get('from_date')),getdate(filters.get('to_date')))
    for value in daterange:
        s_date = value.strftime('%d-%b')
        columns.append(
            {
            "label": s_date,
            "fieldname": s_date.lower(),
            "fieldtype": "Int",
            "width": 100,
        }
        )
    return columns

def get_date_range(start_date, end_date, as_dict = False):
    dates = [] if not as_dict else {}
    for n in range(int((end_date - start_date).days)):
        if not as_dict:
            dates.append(start_date + timedelta(n))
        else:
            dates[start_date + timedelta(n)]=(start_date + timedelta(n)).strftime('%d-%b').lower()
    if not as_dict:
        dates.append(end_date) if not as_dict else dates.append({end_date:end_date.strftime('%d-%b').lower()})
    else:
        dates[end_date]=(end_date).strftime('%d-%b').lower()

    return dates
