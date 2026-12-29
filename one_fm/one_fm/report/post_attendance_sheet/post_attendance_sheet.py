# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt

from __future__ import unicode_literals
import frappe
from frappe.utils import cstr, cint, getdate
from frappe import msgprint, _
from frappe.query_builder.functions import Count
from frappe.desk.query_report import get_report_doc
from pypika.functions import Extract
from calendar import monthrange
import datetime

GROUP_BY_FIELDS = ("branch", "grade", "department", "designation")

status_map = {
	"Absent": "A",
	"Half Day": "HD",
	"Holiday": "<b>H</b>",
	"Weekly Off": "<b>WO</b>",
	"On Leave": "L",
	"Present": "P",
	"Work From Home": "WFH",
    "Unmarked": " "
	}

day_abbr = [
	"Mon",
	"Tue",
	"Wed",
	"Thu",
	"Fri",
	"Sat",
	"Sun"
]

def execute(filters=None):
	if not filters: filters = {}

	if filters.hide_year_field == 1:
		filters.year = 2020

	conditions, filters = get_conditions(filters)
	columns, days = get_columns(filters)
	
	att_map = get_attendance_list(conditions, filters)
	if filters.group_by:
		if filters.group_by == "Operations Role":
			att_map = get_attendance_list_post(conditions, filters)
			emp_map, group_by_parameters = get_employee_details_post(filters)
		else:
			emp_map, group_by_parameters = get_employee_details(filters.group_by, filters.company)		
		
		holiday_list = []
		for parameter in group_by_parameters:
			h_list = [emp_map[parameter][d]["holiday_list"] for d in emp_map[parameter] if emp_map[parameter][d]["holiday_list"]]
			holiday_list += h_list
	else:
		emp_map = get_employee_details(filters.group_by, filters.company)
		holiday_list = [emp_map[d]["holiday_list"] for d in emp_map if emp_map[d]["holiday_list"]]
	
	if not att_map:
		return columns, [], None, None

	#print(emp_map)
	default_holiday_list = frappe.get_cached_value('Company',  filters.get("company"),  "default_holiday_list")
	holiday_list.append(default_holiday_list)
	holiday_list = list(set(holiday_list))
	holiday_map = get_holiday(holiday_list, filters["start_date"], filters["end_date"])

	data = []

	leave_list = None
	if filters.summarized_view:
		leave_types = frappe.qb.from_("Leave Type").select("name").run(pluck=True)
		leave_list = [d + ":Float:120" for d in leave_types]
		columns.extend(leave_list)
		columns.extend([_("Total Late Entries") + ":Float:120", _("Total Early Exits") + ":Float:120"])

	if filters.group_by:
		emp_att_map = {}
		for parameter in group_by_parameters:
			emp_map_set = set([key for key in emp_map[parameter].keys()])
			att_map_set = set([key for key in att_map.keys()])
			if (att_map_set & emp_map_set):
				parameter_row = ["<b>"+ parameter + "</b>"] + ['' for day in range(filters["total_days_in_month"] + 2)]
				data.append(parameter_row)
				#print(emp_map[parameter])
				if filters.group_by == "Operations Role":
				    record, emp_att_data = add_data_post(parameter , emp_map[parameter], att_map, filters, holiday_map, conditions, default_holiday_list, leave_list=leave_list)
				else:
				    record, emp_att_data = add_data(emp_map[parameter], att_map, filters, holiday_map, conditions, default_holiday_list, leave_list=leave_list)
				emp_att_map.update(emp_att_data)
				data += record
	else:
		record, emp_att_map = add_data(emp_map, att_map, filters, holiday_map, conditions, default_holiday_list, leave_list=leave_list)
		data += record
	#print(data)
	chart_data = get_chart_data(emp_att_map, days)

	return columns, data, None, chart_data

def get_chart_data(emp_att_map, days):
	labels = []
	datasets = [
		{"name": "Absent", "values": []},
		{"name": "Present", "values": []},
		{"name": "Leave", "values": []},
	]
	for idx, day in enumerate(days, start=0):
		p = day.replace("::65", "")
		labels.append(day.replace("::65", ""))
		total_absent_on_day = 0
		total_leave_on_day = 0
		total_present_on_day = 0
		total_holiday = 0
		for emp in emp_att_map.keys():
			if emp_att_map[emp][idx]:
				if emp_att_map[emp][idx] == "A":
					total_absent_on_day += 1
				if emp_att_map[emp][idx] in ["P", "WFH"]:
					total_present_on_day += 1
				if emp_att_map[emp][idx] == "HD":
					total_present_on_day += 0.5
					total_leave_on_day += 0.5
				if emp_att_map[emp][idx] == "L":
					total_leave_on_day += 1


		datasets[0]["values"].append(total_absent_on_day)
		datasets[1]["values"].append(total_present_on_day)
		datasets[2]["values"].append(total_leave_on_day)


	chart = {
		"data": {
			'labels': labels,
			'datasets': datasets
		}
	}

	chart["type"] = "line"

	return chart
def get_day_off(employee,filters):
	#{'HR-EMP-00002': {1: ['Absent', None]}, 'HR-EMP-00003': {3: ['Present', 'ERPNext Developer']}}
	day_off_list = frappe.get_all("Employee Schedule", {"date":['between', (filters["start_date"], filters["end_date"])],"employee_availability":"Day Off", "employee":employee},["date"])
	lists={}
	for day_off in day_off_list:
		dates = day_off.date
		day = int(dates.strftime("%d"))
		lists.setdefault(employee, frappe._dict()).setdefault(day, "")
		lists[employee][day] = "Weekly Off"
	return(lists)

def add_data_post(parameter, employee_map, att_map, filters, holiday_map, conditions, default_holiday_list, leave_list=None):

	record = []
	emp_att_map = {}
	for emp in employee_map:
		emp_det = employee_map.get(emp)
		if not emp_det or emp not in att_map:
			continue

		row = []
		if filters.group_by:
			row += [" "]
		row += [emp, emp_det.employee_name]

		total_p = total_a = total_l = total_h = total_um= 0.0
		emp_status_map = []
		day_off = get_day_off(emp,filters)
		for day in range(filters["total_days_in_month"]):
			status = None
			if att_map.get(emp).get(day + 1):
				if att_map.get(emp).get(day + 1)[1] == parameter:
				    status = att_map.get(emp).get(day + 1)[0]
			else:
				if day_off:
				    status = day_off.get(emp).get(day + 1)

			if status is None and holiday_map:
				emp_holiday_list = emp_det.holiday_list if emp_det.holiday_list else default_holiday_list

				if emp_holiday_list in holiday_map:
					for idx, ele in enumerate(holiday_map[emp_holiday_list]):
						if day+1 == holiday_map[emp_holiday_list][idx][0]:
							if holiday_map[emp_holiday_list][idx][1]:
								status = "Weekly Off"
							else:
								status = "Holiday"
							total_h += 1

			abbr = status_map.get(status, "")
			emp_status_map.append(abbr)

			if  filters.summarized_view:
				if status == "Present" or status == "Work From Home":
					total_p += 1
				elif status == "Absent":
					total_a += 1
				elif status == "On Leave":
					total_l += 1
				elif status == "Half Day":
					total_p += 0.5
					total_a += 0.5
					total_l += 0.5
				elif not status:
					total_um += 1

		if not filters.summarized_view:
			row += emp_status_map

		if filters.summarized_view:
			row += [total_p, total_l, total_a, total_h, total_um]

		if not filters.get("employee"):
			filters.update({"employee": emp})
			conditions = conditions + ["employee"]
		elif not filters.get("employee") == emp:
			filters.update({"employee": emp})

		if filters.summarized_view:
			leave_details = get_leave_details(conditions, filters)
			time_default_counts = get_late_and_early_counts(conditions, filters)


			leaves = {}
			for d in leave_details:
				if d.status == "Half Day":
					d.count = d.count * 0.5
				if d.leave_type in leaves:
					leaves[d.leave_type] += d.count
				else:
					leaves[d.leave_type] = d.count

			for d in leave_list:
				if d in leaves:
					row.append(leaves[d])
				else:
					row.append("0.0")

			row.extend(time_default_counts)
		emp_att_map[emp] = emp_status_map
		record.append(row)

	return record, emp_att_map


def add_data(employee_map, att_map, filters, holiday_map, conditions, default_holiday_list, leave_list=None):

	record = []
	emp_att_map = {}
	for emp in employee_map:
		emp_det = employee_map.get(emp)
		if not emp_det or emp not in att_map:
			continue

		row = []
		if filters.group_by:
			row += [" "]
		row += [emp, emp_det.employee_name]

		total_p = total_a = total_l = total_h = total_um= 0.0
		emp_status_map = []
		day_off = get_day_off(emp,filters)
		for day in range(filters["total_days_in_month"]):
			status = None
			status = att_map.get(emp).get(day + 1)
			if not status:
				if day_off:
				    status = day_off.get(emp).get(day + 1)

			if status is None and holiday_map:
				emp_holiday_list = emp_det.holiday_list if emp_det.holiday_list else default_holiday_list

				if emp_holiday_list in holiday_map:
					for idx, ele in enumerate(holiday_map[emp_holiday_list]):
						if day+1 == holiday_map[emp_holiday_list][idx][0]:
							if holiday_map[emp_holiday_list][idx][1]:
								status = "Weekly Off"
							else:
								status = "Holiday"
							total_h += 1

			abbr = status_map.get(status, "")
			emp_status_map.append(abbr)

			if  filters.summarized_view:
				if status == "Present" or status == "Work From Home":
					total_p += 1
				elif status == "Absent":
					total_a += 1
				elif status == "On Leave":
					total_l += 1
				elif status == "Half Day":
					total_p += 0.5
					total_a += 0.5
					total_l += 0.5
				elif not status:
					total_um += 1

		if not filters.summarized_view:
			row += emp_status_map

		if filters.summarized_view:
			row += [total_p, total_l, total_a, total_h, total_um]

		if not filters.get("employee"):
			filters.update({"employee": emp})
			conditions = conditions + ["employee"]
		elif not filters.get("employee") == emp:
			filters.update({"employee": emp})

		if filters.summarized_view:
			leave_details = get_leave_details(conditions, filters)
			time_default_counts = get_late_and_early_counts(conditions, filters)


			leaves = {}
			for d in leave_details:
				if d.status == "Half Day":
					d.count = d.count * 0.5
				if d.leave_type in leaves:
					leaves[d.leave_type] += d.count
				else:
					leaves[d.leave_type] = d.count

			for d in leave_list:
				if d in leaves:
					row.append(leaves[d])
				else:
					row.append("0.0")

			row.extend(time_default_counts)
		emp_att_map[emp] = emp_status_map
		record.append(row)

	return record, emp_att_map

def get_columns(filters):
	columns = []

	if filters.group_by:
		columns = [_(filters.group_by)+ ":Link/Branch:120"]

	columns += [
		_("Employee") + ":Link/Employee:120", _("Employee Name") + ":Data/:120"
	]
	days = []
	for day in range(filters["total_days_in_month"]):
		date = str(filters.year) + "-" + str(filters.month)+ "-" + str(day+1)
		day_name = day_abbr[getdate(date).weekday()]
		days.append(cstr(day+1)+ " " +day_name +"::65")
	if not filters.summarized_view:
		columns += days

	if filters.summarized_view:
		columns += [_("Total Present") + ":Float:120", _("Total Leaves") + ":Float:120",  _("Total Absent") + ":Float:120", _("Total Holidays") + ":Float:120", _("Unmarked Days")+ ":Float:120"]
	return columns, days

def get_attendance_rows(conditions, filters):
	at, query = attendance_query(conditions, filters)
	return (
		query.select(at.employee, at.attendance_date, at.status, at.operations_role)
		.where(at.docstatus == 1)
		.orderby(at.employee)
		.orderby(at.attendance_date)
	).run(as_dict=True)

def get_attendance_list(conditions, filters):
	attendance_list = get_attendance_rows(conditions, filters)
	if not attendance_list:
		msgprint(_("No attendance record found"), alert=True, indicator="orange")
	#print(attendance_list)
	att_map = {}

	for d in attendance_list:
		att_map.setdefault(d.employee, frappe._dict()).setdefault(d.attendance_date.day, "")
		att_map[d.employee][d.attendance_date.day] = d.status

	return att_map

def get_attendance_list_post(conditions, filters):
	attendance_list = get_attendance_rows(conditions, filters)
	#print(attendance_list)
    
	if not attendance_list:
		msgprint(_("No attendance record found"), alert=True, indicator="orange")

	att_map = {}
	for d in attendance_list:
		att_map.setdefault(d.employee, frappe._dict()).setdefault(d.attendance_date.day, "")
		att_map[d.employee][d.attendance_date.day] = [d.status,d.operations_role]            
	return att_map

def get_conditions(filters):
	if not (filters.get("month") and filters.get("year")):
		msgprint(_("Please select month and year"), raise_exception=1)

	filters["total_days_in_month"] = monthrange(cint(filters.year), cint(filters.month))[1]
	filters["start_date"] = datetime.date(int(filters["year"]), int(filters["month"]), 1)
	filters["end_date"] = datetime.date(int(filters["year"]), int(filters["month"]), int(filters["total_days_in_month"]))

	conditions = [field for field in ("company", "employee", "project") if filters.get(field)]

	return conditions, filters

def attendance_query(conditions, filters):
	"""Attendance rows of the report month, narrowed by the fields named in conditions."""
	at = frappe.qb.DocType("Attendance")
	query = frappe.qb.from_(at).where(at.attendance_date[filters["start_date"]:filters["end_date"]])
	for field in conditions:
		query = query.where(at[field] == filters.get(field))
	return at, query

def get_leave_details(conditions, filters):
	at, query = attendance_query(conditions, filters)
	return (
		query.select(at.leave_type, at.status, Count("*").as_("count"))
		.where(at.leave_type.isnotnull())
		.groupby(at.leave_type, at.status)
	).run(as_dict=True)

def get_late_and_early_counts(conditions, filters):
	counts = []
	for flag in ("late_entry", "early_exit"):
		at, query = attendance_query(conditions, filters)
		counts.append(query.select(Count("*")).where(at[flag] == 1).run()[0][0])
	return counts

def get_employee_details_post(filters):
	group_by = "operations_role"
	emp_map = {}
	Emp = frappe.qb.DocType("Employee")
	At = frappe.qb.DocType("Attendance")
	employee_details = (
		frappe.qb.from_(Emp)
		.inner_join(At).on(Emp.name == At.employee)
		.select(
			Emp.name, Emp.employee_name, Emp.designation, Emp.department, Emp.branch, Emp.company,
			Emp.holiday_list, At.operations_role,
		)
		.distinct()
		.where(Emp.company == filters.company)
		.where(Extract("month", At.attendance_date) == cint(filters.month))
		.where(Extract("year", At.attendance_date) == cint(filters.year))
	).run(as_dict=True)
	group_by_parameters = []
	if group_by:
		group_by_parameters = list(set(detail.get(group_by, "") for detail in employee_details if detail.get(group_by, "")))
		for parameter in group_by_parameters:
				emp_map[parameter] = {}

	for d in employee_details:
		if group_by and len(group_by_parameters):
			if d.get(group_by, None):
				emp_map[d.get(group_by)][d.name] = d
		else:
			emp_map[d.name] = d
	if not group_by:
		return emp_map
	else:
		return emp_map, group_by_parameters

def get_employee_details(group_by, company):
	emp_map = {}
	Emp = frappe.qb.DocType("Employee")
	query = (
		frappe.qb.from_(Emp)
		.select(
			Emp.name, Emp.employee_name, Emp.designation, Emp.department, Emp.branch, Emp.company,
			Emp.holiday_list,
		)
		.where(Emp.company == company)
	)
	if group_by:
		group_by = group_by.lower()
		if group_by not in GROUP_BY_FIELDS:
			frappe.throw(_("Invalid Group By"))
		query = query.orderby(Emp[group_by])

	employee_details = query.run(as_dict=True)

	group_by_parameters = []
	if group_by:
		group_by_parameters = list(set(detail.get(group_by, "") for detail in employee_details if detail.get(group_by, "")))
		for parameter in group_by_parameters:
				emp_map[parameter] = {}


	for d in employee_details:
		if group_by and len(group_by_parameters):
			if d.get(group_by, None):

				emp_map[d.get(group_by)][d.name] = d
		else:
			emp_map[d.name] = d

	if not group_by:
		return emp_map
	else:
		return emp_map, group_by_parameters

def get_holiday(holiday_list, start_date, end_date):
	holiday_map = frappe._dict()
	Holiday = frappe.qb.DocType("Holiday")
	for d in holiday_list:
		if d:
			rows = (
				frappe.qb.from_(Holiday)
				.select(Holiday.holiday_date, Holiday.weekly_off)
				.where(Holiday.parent == d)
				.where(Holiday.holiday_date[start_date:end_date])
			).run()
			holiday_map.setdefault(d, [(holiday_date.day, weekly_off) for holiday_date, weekly_off in rows])

	return holiday_map

@frappe.whitelist()
def get_attendance_years():
	get_report_doc("Post Attendance Sheet")
	Record = frappe.qb.DocType("Attendance")
	year = Extract("year", Record.attendance_date)
	year_list = frappe.qb.from_(Record).select(year).distinct().orderby(year, order=frappe.qb.desc).run(pluck=True)
	if not year_list:
		year_list = [getdate().year]
	return "\n".join(str(year) for year in year_list)