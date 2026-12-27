# Copyright (c) 2022, ONE FM and contributors
# For license information, please see license.txt

import frappe
from frappe.utils import *
import datetime
from collections import Counter
from frappe.desk.query_report import get_report_doc
from pypika.functions import Extract
from frappe.query_builder.functions import Count

def execute(filters=None):
	if not filters: filters = {}

	if not (filters.month and filters.year):
		msgprint(_("Please select month and year"), raise_exception=1)

	columns, data =  get_columns(filters), get_data(filters)
	return columns, data

def get_columns(filters):
	return [
		{
			"label": ("Employee ID"),
			"fieldname": "employee_id",
			"fieldtype": "Link",
			"options": "Employee",
			"width": 120,
		},
		{
			"label": ("Employee Name"),
			"fieldname": "employee_name",
			"fieldtype": "Data",
			"width": 180,
		},
		{
			"label": ("Project"),
			"fieldname": "project",
			"fieldtype": "Link",
			"options": "Project",
			"width": 120,
		},
		{
			"label": ("Work Permit Salary"),
			"fieldname": "work_permit_salary",
			"fieldtype": "Currency",
			"width": 150,
		},
		{
			"label": ("Base Salary"),
			"fieldname": "base",
			"fieldtype": "Currency",
			"width": 120,
		},
		{
			"label": ("Civil ID"),
			"fieldname": "one_fm_civil_id",
			"options": "Journal Entry",
			"width": 140,
		},
		{
			"label": ("Shoon File"),
			"fieldname": "shoon_file",
			"fieldtype": "Link",
			"options": "PAM File",
			"width": 120,
		},
		{
			"label": ("Bank Account"),
			"fieldname": "bank_ac_no",
			"fieldtype": "Link",
			"options": "Bank Account",
			"width": 120,
		},
		{
			"label": ("Start Date"),
			"fieldname": "start_date",
			"fieldtype": "Date",
			"width": 120,
		},
		{
			"label": ("End Date"),
			"fieldname": "end_date",
			"fieldtype": "Date",
			"width": 120,
		},
		{
			"label": ("No. Of Days(Current Month)"),
			"fieldname": "days_in_period",
			"fieldtype": "Int",
			"width": 120,
		},
		{
			"label": ("Holiday List"),
			"fieldname": "holiday_list",
			"fieldtype": "Link",
			"options": "Holiday List",
			"width": 120,
		},
		{
			"label": ("No. of Public holiday"),
			"fieldname": "number_of_public_holiday",
			"fieldtype": "Data",
			"width": 120,
		},
		{
			"label": ("Shift/Non-Shift Worker"),
			"fieldname": "shift_work_type",
			"fieldtype": "Data",
			"width": 120,
		},
		{
			"label": ("Attendance By TimeSheet"),
			"fieldname": "att_by_timesheet",
			"fieldtype": "Int",
			"width": 120,
		},
		{
			"label": ("Auto Attendance"),
			"fieldname": "auto_attendance",
			"fieldtype": "Int",
			"width": 120,
		},
		{
			"label": ("Day off Type"),
			"fieldname": "day_off_category",
			"fieldtype": "Data",
			"width": 120,
		},
		{
			"label": ("Days Off(Employee Docs)"),
			"fieldname": "number_of_days_off",
			"fieldtype": "Data",
			"width": 120,
		},
		{
			"label": ("Theoretical Days Off"),
			"fieldname": "theoretical_days_off",
			"fieldtype": "Int",
			"width": 120,
		},
		{
			"label": ("Theoretical Working Days"),
			"fieldname": "theoretical_working_days",
			"fieldtype": "Int",
			"width": 120,
		},
		{
			"label": ("Scheduled Working Days"),
			"fieldname": "working_days",
			"fieldtype": "Int",
			"width": 120,
		},
		{
			"label": ("Days Off (Roster)"),
			"fieldname": "do_roster",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("OT Days Off (Roster)"),
			"fieldname": "do_ot",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("Present Days (Attendance)"),
			"fieldname": "present_days",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("Days Off (Attendance)"),
			"fieldname": "do_att",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("Public Holidays(Attendance)"),
			"fieldname": "att_public_holidays",
			"fieldtype": "Int",
			"width": 120,
		},
		{
			"label": ("Present OT Days (Attendence)"),
			"fieldname": "present_days_ot",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("Sick Leave"),
			"fieldname": "sl",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("Annual Leave"),
			"fieldname": "al",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("Other Leave"),
			"fieldname": "ol",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("No. of Absent"),
			"fieldname": "ab",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("Payment Days(Basic)"),
			"fieldname": "pd",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("Payment Days(OT)"),
			"fieldname": "pdot",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
		{
			"label": ("Total"),
			"fieldname": "total",
			"fieldtype": "Int",
			"default": 0,
			"width": 180,
		},
	]

def get_data(filters):
	data = []
	if not filters:
		return

	report_date = str(filters["year"]) + "-" + str(filters["month"]) + "-1"

	first_day_of_month = str(get_first_day(report_date))
	last_day_of_month = str(get_last_day(report_date))
	query = get_payroll_employees(first_day_of_month, last_day_of_month)

	# payroll_cycle = get_payroll_cycle(filters)
	employee_list = get_employee_list(query)

	attendance_by_employee = get_attendance(employee_list)

	for i in query:
		i.days_in_period = (i.end_date - i.start_date).days + 1
		att_project = attendance_by_employee.get(i.employee_id)
		if att_project:
			i.do_ot = att_project['do_ot']
			i.present_days = att_project['present_days']
			i.present_days_ot = att_project['present_days_ot']
			i.do_att = att_project['do_att']
			i.sl = att_project['sl']
			i.al = att_project['al']
			i.ol = att_project['ol']
			i.ab = att_project['ab']
			i.att_public_holidays = att_project['h']
			i.number_of_public_holiday = att_project['ph']
			if i.shift_work_type == 1:
				i.shift_work_type = "Shift Worker"
				i.do_roster = att_project['do_roster_se']
				i.working_days = att_project['working_days']
			else:
				i.shift_work_type = "Non-Shift Worker"
				i.do_roster = att_project['do_roster_nse']
				i.working_days = i.days_in_period - i.do_roster - i.att_public_holidays
			
		i.theoretical_days_off = theoretical_days_off(i.day_off_category, i.number_of_days_off, i.start_date, i.end_date)
		i.theoretical_working_days = i.days_in_period - i.theoretical_days_off
		i.pd = i.present_days + i.do_att + i.sl + i.al + i.ol + i.att_public_holidays
		i.pdot = i.present_days_ot + i.do_ot
		i.total = i.present_days + i.do_att + i.sl + i.al + i.ol + i.ab + i.att_public_holidays

	if not query:
		frappe.msgprint(("No Payroll Submitted or Salary Slip Created from the Payroll Entry this month!"), alert=True, indicator="Blue")

	return query

def get_payroll_employees(first_day_of_month, last_day_of_month):
	e = frappe.qb.DocType("Employee")
	ssa = frappe.qb.DocType("Salary Structure Assignment")
	ped = frappe.qb.DocType("Payroll Employee Detail")
	pe = frappe.qb.DocType("Payroll Entry")
	at = frappe.qb.DocType("Attendance")
	return (
		frappe.qb.from_(e)
		.inner_join(ssa).on(e.name == ssa.employee)
		.inner_join(ped).on(e.name == ped.employee)
		.inner_join(pe).on(pe.name == ped.parent)
		.inner_join(at).on(at.employee == e.name)
		.select(
			e.name.as_("employee_id"), e.employee_name, e.project, e.work_permit_salary, e.one_fm_civil_id,
			e.bank_ac_no, e.day_off_category, e.shift_working.as_("shift_work_type"),
			e.attendance_by_timesheet.as_("att_by_timesheet"), e.auto_attendance, e.holiday_list,
			e.number_of_days_off, e.pam_file_number.as_("shoon_file"), ssa.base, pe.start_date, pe.end_date,
		)
		.distinct()
		.where(ssa.docstatus == 1)
		.where(pe.end_date[first_day_of_month:last_day_of_month])
		.where(at.attendance_date[pe.start_date:pe.end_date])
		.where(at.roster_type == "Basic")
		.where(pe.salary_slips_created == 1)
		.groupby(e.name)
		.orderby(e.name)
	).run(as_dict=True)

def get_employee_list(query):
	employee = {}
	for q in query:
		employee[q.employee_id] = {}
		employee[q.employee_id]['start_date'] = q.start_date
		employee[q.employee_id]['end_date'] = q.end_date
	return employee


# def get_payroll_cycle(filters):
# 	settings = frappe.get_doc("HR and Payroll Additional Settings")
# 	default_date = settings.payroll_date


# 	end_date = datetime.date(int(filters["year"]), int(filters["month"]), int(default_date))
# 	payroll_cycle = {
# 		'Other': {
# 			'start_date': add_days(add_months(datetime.date(int(filters["year"]),int(filters["month"]), int(default_date)), -1), -1),
# 			'end_date': datetime.date(int(filters["year"]), int(filters["month"]), int(default_date))

# 			}
# 		}

# 	for row in settings.project_payroll_cycle:
# 		if row.payroll_start_day == 'Month Start':
# 			row.payroll_start_day = 1
# 		payroll_cycle[row.project] = {

# 			'start_date':add_days(add_months(datetime.date(int(filters["year"]), int(filters["month"]), int(row.payroll_start_day)), -1), -1),
# 			'end_date':datetime.date(int(filters["year"]), int(filters["month"]), int(row.payroll_start_day)),
# 		}

# 	return payroll_cycle

def theoretical_days_off(day_off_category, number_of_days_off, start_date, end_date):
	if day_off_category == "Monthly":
		return number_of_days_off
	else:
		no_of_days = (end_date - start_date).days 
		weeks = no_of_days // 7
		return weeks * number_of_days_off

def get_attendance(employee_list):
	attendance_dict = {}
	for employee in employee_list:
		start_time = time.time()
		start_date = employee_list[employee]['start_date']
		end_date = employee_list[employee]['end_date']
		attendance_dict[employee]={'working_days':0, 'do_roster_se':0, 'do_ot': 0, 'do_roster_nse':0, 'present_days': 0, 'present_days_ot':0, 'sl':0, 'al':0, 'ab':0, 'ol':0, 'do_att':0, 'h':0}
		
		period = {"employee": employee, "roster_type": "Basic"}
		schedule = {**period, "date": ["between", [start_date, end_date]]}
		marked = {**period, "attendance_date": ["between", [start_date, end_date]]}
		working_days = frappe.db.count("Employee Schedule", {**schedule, "employee_availability": "Working"})
		days_off = {**schedule, "employee_availability": "Day Off"}
		day_off = frappe.db.count("Employee Schedule", {**days_off, "day_off_ot": 0})
		day_off_ot = frappe.db.count("Employee Schedule", {**days_off, "day_off_ot": 1})

		holidays = {
			"parent": cstr(frappe.db.get_value("Employee", employee, "holiday_list")),
			"holiday_date": ["between", [start_date, end_date]],
		}
		do_roster_nse = frappe.db.count("Holiday", {**holidays, "weekly_off": 1})
		ph = frappe.db.count("Holiday", {**holidays, "weekly_off": 0})
		attendance = Counter(frappe.get_all("Attendance", filters=marked, pluck="status"))
		present_days_ot = frappe.db.count(
			"Attendance", {**marked, "roster_type": "Over-Time", "status": ["in", ["Present", "Work From Home"]]}
		)
		attendance_leave_details = get_leave_counts(employee, start_date, end_date)
		attendance_dict[employee]['working_days'] = working_days
		attendance_dict[employee]['do_roster_se'] = day_off
		attendance_dict[employee]['do_ot'] = day_off_ot
		attendance_dict[employee]['do_roster_nse'] = do_roster_nse
		attendance_dict[employee]['do_att'] = attendance["Day Off"]
		attendance_dict[employee]['present_days'] = attendance["Present"] + attendance["Work From Home"]
		attendance_dict[employee]['present_days_ot']  = present_days_ot
		attendance_dict[employee]['ab'] = attendance["Absent"]
		attendance_dict[employee]['h'] = attendance["Holiday"]
		attendance_dict[employee]['ph'] = ph if attendance else 0
		for row in attendance_leave_details:
			if row.leave_type == 'Sick Leave':
				attendance_dict[employee]['sl'] = row.leave_count
			elif row.leave_type == 'Annual Leave':
				attendance_dict[employee]['al'] = row.leave_count
			else:
				attendance_dict[employee]['ol'] = row.leave_count
	return attendance_dict

def get_leave_counts(employee, start_date, end_date):
	at = frappe.qb.DocType("Attendance")
	return (
		frappe.qb.from_(at)
		.select(at.leave_type, Count(at.leave_type).as_("leave_count"))
		.where(at.employee == employee)
		.where(at.status == "On Leave")
		.where(at.attendance_date[start_date:end_date])
		.groupby(at.leave_type)
	).run(as_dict=True)


@frappe.whitelist()
def get_attendance_years():
	get_report_doc("Payroll Report")
	Record = frappe.qb.DocType("Attendance")
	year = Extract("year", Record.attendance_date)
	year_list = frappe.qb.from_(Record).select(year).distinct().orderby(year, order=frappe.qb.desc).run(pluck=True)
	if not year_list:
		year_list = [getdate().year]
	return "\n".join(str(year) for year in year_list)
