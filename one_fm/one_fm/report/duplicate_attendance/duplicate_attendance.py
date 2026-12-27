# Copyright (c) 2024, ONE FM and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.query_builder.functions import Count


def execute(filters=None):
    columns, data = get_columns(filters), get_data(filters)
    return columns, data

def get_columns(filters):
    return [
        _("Employee") + ":Link/Employee:200",
        _("Employee Name") + "::350",
        _("Number Of Attendance Records") + "::250",
        _("Action") + "::250",
        ]

def get_data(filters):
    attendance_date = filters.get("attendance_date")
    roster_type = filters.get("roster_type")
    status = filters.get("status")

    Attendance = frappe.qb.DocType("Attendance")
    query = (
        frappe.qb.from_(Attendance)
        .select(
            Attendance.name, Attendance.employee, Attendance.employee_name, Attendance.attendance_date,
            Attendance.roster_type, Count(Attendance.name).as_("records"),
        )
        .where(Attendance.attendance_date == attendance_date)
        .where(Attendance.roster_type == roster_type)
        .groupby(Attendance.employee, Attendance.attendance_date, Attendance.roster_type)
        .having(Count(Attendance.name) > 1)
    )

    # Attach status with base query if set in filter
    if status:
        query = query.where(Attendance.status == status)

    result = query.run(as_dict=True)

    data = []

    for item in result:
        data.append([
            item.employee,
            item.employee_name,
            item.records,
            '<a target="_blank" href="/app/attendance?employee={employee}&attendance_date={date}&roster_type={roster_type}">View Records</a>'.format(employee=item.employee, date=attendance_date, roster_type=roster_type)
        ])

    return data


