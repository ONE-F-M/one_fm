# Copyright (c) 2023, ONE FM and contributors
# For license information, please see license.txt

import frappe
import time
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils import getdate
from datetime import timedelta, date


def execute(filters=None):
    columns, data = [], []
    columns = get_columns(filters)
    data = fetch_data(filters)
    return columns, data

def use_the_app(date):
    return len(set(get_checked_in_employees(date)))

def get_checked_in_employees(date):
    return frappe.get_all("Employee Checkin", filters={"date": date}, pluck="employee")
    

def fetch_no_checkin(date,active_employees):
    employee_list = set(get_checked_in_employees(date))
    if employee_list:
        return len([one for one in active_employees if one not in employee_list])
    return 0
        



def get_not_applicable(date,active_employees):
    shift_employees = get_assigned_shift(date)
    schedule_employees = get_scheduled_employees(date)
    result_set = [e for e in active_employees if e not in shift_employees and e not in schedule_employees]
    return len(result_set)


def get_scheduled_employees(date):
    return frappe.get_all("Employee Schedule", filters={"date": date}, pluck="employee")
    

def get_assigned_shift(date):
    return frappe.get_all("Shift Assignment", filters={"start_date": date}, pluck="employee")


def get_exited_employees(date):
    # Get the count of justified records from that date
    return frappe.db.count("Employee", {"status": "Left", "relieving_date": date})
    


def get_row(value,datapack):
    for index, item in enumerate(datapack):
        if item.get('attendance_value') == value:
            return index
        

def get_justified(selected_date):
    #Get the count of justified records from that date
    Check = frappe.qb.DocType("Attendance Check")
    return (
        frappe.qb.from_(Check)
        .select(Count(Check.justification))
        .where(Check.docstatus == 1)
        .where(Check.date == selected_date)
        .where(Check.justification.isnotnull())
    ).run()[0][0]

def get_day_counts(cur_date):
    def attendance(status, **filters):
        return frappe.db.count("Attendance", {"docstatus": 1, "status": status, "attendance_date": cur_date, **filters})

    return frappe._dict(
        absent=frappe.db.count("Attendance Check", {"docstatus": 1, "attendance_status": "Absent", "date": cur_date}),
        day_off=attendance("Day Off"),
        sick_leave=attendance("On Leave", leave_type="Sick Leave"),
        annual_leave=attendance("On Leave", leave_type="Annual Leave"),
        work_from_home=attendance("Work From Home"),
    )




def update_data(cur_date,dates,datapack,active_employees):
    day_values = {}
    value_fields = ['Use the App','Justified','Absent (AB)','Day Off (DO)','Sick Leave (SL)',\
              'Annual Leave (AL)','Work From Home (WFH)','Exited (EX)',"NA","Didn't Use the App"]
    #Get the attendance for each day
    sql_result = [get_day_counts(cur_date)]
    for one in value_fields:
        if (datapack):
            index = get_row(one,datapack)
            if index not in [None]:
                data_dict = datapack[index]
            else:
                data_dict = {
                        'attendance_value':one,
                        'parent':'Total',
                        'indent':1
                        }
            if one == "Use the App" and sql_result:
                data_dict[dates[cur_date]] = use_the_app(cur_date)
                day_values['present'] = data_dict[dates[cur_date]]
            elif one == "Absent (AB)" and sql_result:
                data_dict[dates[cur_date]] = int(sql_result[0].absent)
                day_values['absent'] = int(sql_result[0].absent)
            elif one == "Day Off (DO)" and sql_result:
                data_dict[dates[cur_date]] = int(sql_result[0].day_off)
                day_values['day_off'] = int(sql_result[0].day_off)
            elif one == "Sick Leave (SL)" and sql_result:
                data_dict[dates[cur_date]] = int(sql_result[0].sick_leave)
                day_values['sick_leave'] = int(sql_result[0].sick_leave)
            elif one == "Annual Leave (AL)" and sql_result:
                data_dict[dates[cur_date]] = int(sql_result[0].annual_leave)
                day_values['annual_leave'] = int(sql_result[0].annual_leave)
            elif one == "Work From Home (WFH)" and sql_result:
                data_dict[dates[cur_date]] =int(sql_result[0].work_from_home)
                day_values['work_from_home'] = int(sql_result[0].work_from_home)
            elif one == "Justified" and sql_result:
                data_dict[dates[cur_date]] = get_justified(cur_date)
                day_values['justified'] = get_justified(cur_date)
            elif one == "Exited (EX)" and sql_result:
                data_dict[dates[cur_date]] = get_exited_employees(cur_date)
                day_values['exited'] = get_exited_employees(cur_date)
            elif one == "NA" and sql_result:
                data_dict[dates[cur_date]] = get_not_applicable(cur_date,active_employees)
                day_values['na'] = data_dict[dates[cur_date]]
            elif one == "Didn't Use the App" and sql_result:
                data_dict[dates[cur_date]] = get_no_app_use(day_values,cur_date,active_employees)
            if index  or data_dict:
                if index not in [None]:
                    datapack[index] = data_dict
                elif data_dict:
                    datapack.append(data_dict)
                
        else:
            data_dict = {}
            data_dict = {
                        'attendance_value':one,
                        'parent':'Total',
                        'indent':1
                        }
            if one == "Use the App" and sql_result:
                data_dict[dates[cur_date]] = use_the_app(cur_date)
                day_values['present'] = data_dict[dates[cur_date]]
            
        
            datapack.append(data_dict)
                
        
    return datapack
        
        

def get_no_app_use(day_values,cur_date,active_employees):
    
    no_app = fetch_no_checkin(cur_date,active_employees)    
    return (no_app-(day_values.get('justified',0)+day_values.get('day_off',0)+day_values.get('work_from_home',0)+day_values.get('absent',0)+day_values.get('annual_leave',0)+day_values.get('sick_leave',0)+day_values.get('exited',0)+day_values.get('na',0)))




def fetch_data(filters):
    active_employee = frappe.get_list("Employee", {"status":"Active"},['name'])
    active_employees = [emp.name for emp in active_employee]
    datapack = [] 
    column_names = get_date_range(getdate(filters.get('from_date')),getdate(filters.get('to_date')),as_dict=1)
    for each in column_names:
        datapack=update_data(each,column_names,datapack,active_employees)
    return datapack
        
    

def get_date_range(start_date, end_date,as_dict = False):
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
    
        


def get_columns(filters):
    #Ensure that the dates follow the correct format
    if getdate(filters.get('from_date')) > getdate(filters.get('to_date')):
        frappe.throw("From date cannot be after To Date")
    columns = [{
			"label": " ",
			"fieldname": 'attendance_value',
			"fieldtype": "Data",
			"width": 200,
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
        
        
        