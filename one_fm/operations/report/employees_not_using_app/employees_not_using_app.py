# Copyright (c) 2023, ONE FM and contributors
# For license information, please see license.txt
"""
	THIS REPORT GENERATES LIST OF USERS WITH NO ATTENDANCE
	THIS MEAN THAT THEY NEITHER HAVE LEAVE, WORK FROM HOME, TIMESHEETNOR HOLIDAY
	IF USER IS NOT HR, THE REPORT IS LOCKED TO THE USER RECORD AS THE SUPERVISOR
"""

import frappe
from frappe import _


def execute(filters=None):
	columns, data = get_columns(), get_data(filters)
	return columns, data


def get_data(filters):
	Assignment = frappe.qb.DocType("Shift Assignment")
	Shift = frappe.qb.DocType("Operations Shift")
	Employee = frappe.qb.DocType("Employee")
	Attendance = frappe.qb.DocType("Attendance")
	absent = (
		frappe.qb.from_(Attendance)
		.select(Attendance.employee)
		.where(Attendance.attendance_date == filters.date)
		.where(Attendance.status == "Absent")
	)
	query = (
		frappe.qb.from_(Assignment)
		.inner_join(Shift).on(Shift.name == Assignment.shift)
		.inner_join(Employee).on(Assignment.employee == Employee.name)
		.select(
			Assignment.employee, Assignment.employee_name, Assignment.start_date, Shift.supervisor,
			Shift.supervisor_name, Assignment.name.as_("shift_assignment"),
			Assignment.shift.as_("operations_shift"), Employee.employee_id,
		)
		.where(Assignment.start_date == filters.date)
		.where(Assignment.company == filters.company)
		.where(Assignment.employee.isin(absent))
		.orderby(Assignment.employee_name)
	)
	if filters.supervisor:
		query = query.where(Shift.supervisor == filters.supervisor)
	return query.run(as_dict=True)

def get_columns():
	return [
		{
			'fieldname': 'employee',
			'label': _('Employee'),
			'fieldtype': 'Link',
			'options': 'Employee',
			'width': 150
		},
		{
			'fieldname': 'employee_name',
			'label': _('Employee Name'),
			'fieldtype': 'Data',
			'width': 200
		},
		{
			'fieldname': 'employee_id',
			'label': _('Employee ID'),
			'fieldtype': 'Data',
			'width': 120
		},
		{
			'fieldname': 'start_date',
			'label': _('Date'),
			'fieldtype': 'Date',
			'width': 120,
		},
		{
			'fieldname': 'supervisor',
			'label': _('Supervisor'),
			'fieldtype': 'Link',
			'options': 'Employee',
			'width': 120,
		},
		{
			'fieldname': 'supervisor_name',
			'label': _('Supervisor Name'),
			'fieldtype': 'Data',
			'width': 200,
		},
		{
			'fieldname': 'shift_assignment',
			'label': _('Shift Assignment'),
			'fieldtype': 'Link',
			'options': 'Shift Assignment',
			'width': 280,
		},
		{
			'fieldname': 'operations_shift',
			'label': _('Operations Shift'),
			'fieldtype': 'Link',
			'options': 'Operations Shift',
			'width': 350,
		},
	]
