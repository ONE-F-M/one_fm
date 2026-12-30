# Copyright (c) 2022, ONE FM and contributors
# For license information, please see license.txt

from datetime import datetime
import frappe
from frappe import _
from frappe.utils import today, add_days, getdate, get_last_day
from one_fm.utils import get_week_start_end

def execute(filters=None):
	columns, data = get_columns(), get_data(filters)
	return columns, data


def get_data(filters):
	results = []
	month_start = getdate().replace(day=1, month=int(filters.get('month')), year=int(filters.get('year')))
	month_end = get_last_day(month_start)
	today = getdate()

	shift_types_list = frappe.db.get_list("Shift Type", fields=['name', 'duration'])
	shift_types_dict = {}
	for i in shift_types_list:
		shift_types_dict[i.name] = i.duration
	# Get active contracts in the given month of the given year
	contracts_detail = get_active_contracts(month_start, month_end)
	for row in contracts_detail:
		if row.rate_type=='Monthly':
			row.days_off_cat = row.days_off_category
			row.employee_schedule = 0
			row.post_schedule = 0
			row.projection = 0
			row.projection_rate = 0
			row.live_projection = 0
			row.live_projection_rate = 0
			row.es_qty = 0 # employee schedule qty
			row.ps_qty = 0 # post schedule qty
			row.ea_qty = 0 # employee attendance qty
			working_days = 0 # total number of working days for each item
			working_days_type = ''
			if row.off_type=='Full Month': # working days is number of days in the current month
				working_days = month_end.day
				working_days_type = 'Monthly'
			elif row.off_type=='Days Off':
				if row.days_off_category=='Monthly':
					working_days_type = 'Monthly'
					working_days = month_end.day - row.no_of_days_off
				elif row.days_off_category=='Weekly':
					working_days_type = 'Weekly'
					working_days = 26 #28 - row.no_of_days_off*4
					# month_start = get_week_start_end(month_start).start
					# month_end = add_days(month_start, 27)# for weekly rate, start day to 28th day from start date


			roles = get_sale_item_roles(row.item_code, row.project)
			if roles:
				# Find post schedule from month/week start to month/week end
				post_schedule = frappe.db.count("Post Schedule", filters={
					'project':row.project,
					'operations_role': ['IN', roles],
					'date': ['BETWEEN', [month_start, month_end]]}
				)
				# Find employee schedule from month start to month end
				employee_schedule_list = frappe.db.get_list("Employee Schedule", filters={
					'project':row.project,
					'operations_role': ['IN', roles],
					'employee_availability': 'Working',
					'date': ['BETWEEN', [month_start, month_end]]},
					fields=['name', 'shift_type'],
					ignore_permissions=True
				)
				employee_schedule = len(employee_schedule_list)

				attendance = frappe.db.count("Attendance", filters={
					'docstatus': 1,
					'project':row.project,
					'operations_role': ['IN', roles],
					'status': ['IN', ['Present', 'Work From Home', 'On Leave']],
					'attendance_date': ['BETWEEN', [month_start, month_end]]}
				)
				
				
				row.es_qty = round(employee_schedule / working_days if working_days else 0, 2)
				row.ps_qty = round(post_schedule / working_days if working_days else 0, 2)
				row.ea_qty = round(attendance/working_days if working_days else 0, 2)
				row.projection = round((row.es_qty/row.ps_qty) * row.count if (row.es_qty and row.ps_qty) else 0, 2)
				row.projection_rate = round(row.projection * row.rate, 2)
				row.live_projection = round(((row.es_qty+row.ea_qty)/row.ps_qty)*row.count if (row.es_qty and row.ps_qty) else 0, 2)
				row.live_projection_rate = round(row.live_projection * row.rate, 2)
				# row.employee_schedule = employee_schedule/working_days  if working_days else 0
				# row.post_schedule = post_schedule/working_days if working_days else 0
				# if post_schedule and employee_schedule:
				# 	# Projection = Employee Schedule / Post Schedule
				# 	row.projection = employee_schedule/post_schedule
				# 	row.projection_rate = row.rate*row.projection

				# # Find live projection, if today is in the selected month
				# if today > month_start and today < month_end and post_schedule:
				# 	yesterday = add_days(today, -1)
				# 	# Find attendance from month start to yesterday
				# 	attendance = frappe.db.count("Attendance", filters={
				# 		'docstatus': 1,
				# 		'project':row.project,
				# 		'operations_role': ['IN', roles],
				# 		'status': ['IN', ['Present', 'Work From Home', 'On Leave']],
				# 		'attendance_date': ['BETWEEN', [month_start, yesterday]]},
				# 	)
				# 	# Find employee schedules from today to month end
				# 	schedules = frappe.db.count("Employee Schedule", filters={
				# 		'project':row.project,
				# 		'operations_role': ['IN', roles],
				# 		'employee_availability': 'Working',
				# 		'date': ['BETWEEN', [today, month_end]]}
				# 	)
				# 	if schedules and attendance:
				# 		'''
				# 			Live Projection = [Employee Attendance(From Start of Month till Yesterday)
				# 				+
				# 				Employee Schedule (From Today to End of Month)] / Post Schedule
				# 		'''
				# 		row.live_projection = (attendance + schedules)/post_schedule
				# 		row.live_projection_rate = row.live_projection * row.rate
		else:
			row.days_off_cat = ''

		row.start_date = month_start
		row.end_date = month_end
				
		if not row.start_date:
			print(row.project, row.item_code)
		
		# reset start and end date
		month_start = getdate().replace(day=1, month=int(filters.get('month')), year=int(filters.get('year')))
		month_end = get_last_day(month_start)

	results = contracts_detail
	return results



def get_active_contracts(month_start, month_end):
	con = frappe.qb.DocType("Contracts")
	con_item = frappe.qb.DocType("Contract Item")
	overlaps = (
		((con.start_date <= month_start) & (con.end_date >= month_start))
		| ((con.start_date <= month_end) & (con.end_date >= month_end))
		| con.start_date[month_start:month_end]
		| con.end_date[month_start:month_end]
	)
	return (
		frappe.qb.from_(con)
		.left_join(con_item).on(con_item.parent == con.name)
		.select(
			con.client, con.project, con_item.item_code, con_item.count, con_item.rate, con_item.rate_type,
			con_item.off_type, con_item.days_off_category, con_item.no_of_days_off,
			(con_item.count * con_item.rate).as_("total_rate"),
		)
		.where(con.workflow_state == "Active")
		.where(overlaps)
	).run(as_dict=True)


def get_sale_item_roles(item_code, project):
	Role = frappe.qb.DocType("Operations Role")
	return (
		frappe.qb.from_(Role).select(Role.name).where(Role.sale_item == item_code).where(Role.project == project)
	).run(pluck=True)


def get_columns():
	return [
		{
			'fieldname': 'client',
			'label': _('Client'),
			'fieldtype': 'Link',
			'options': 'Customer',
			'width': 200
		},
		{
			'fieldname': 'project',
			'label': _('Project'),
			'fieldtype': 'Link',
			'options': 'Project',
			'width': 180
		},
		{
			'fieldname': 'item_code',
			'label': _('Item Code'),
			'fieldtype': 'Link',
			'options': 'Item',
			'width': 260,
		},
		{
			'fieldname': 'count',
			'label': _('Count'),
			'fieldtype': 'Int',
			'width': 70,
		},
		{
			'fieldname': 'rate',
			'label': _('Rate'),
			'fieldtype': 'Currency',
			'width': 100,
		},
		{
			'fieldname': 'total_rate',
			'label': _('Total Rate'),
			'fieldtype': 'Currency',
			'width': 120,
		},
		{
			'fieldname': 'start_date',
			'label': _('Start Date'),
			'fieldtype': 'Date',
			'width': 100,
		},
		{
			'fieldname': 'end_date',
			'label': _('End Date'),
			'fieldtype': 'Date',
			'width': 100,
		},
		{
			'fieldname': 'es_qty',
			'label': _('Employee Schedule QTY'),
			'fieldtype': 'Int',
			'width': 150,
			'precision':2
		},
		{
			'fieldname': 'ea_qty',
			'label': _('Employee Attendance QTY'),
			'fieldtype': 'Int',
			'width': 150,
			'precision':2
		},
		{
			'fieldname': 'ps_qty',
			'label': _('Post Schedule QTY'),
			'fieldtype': 'Int',
			'width': 150,
			'precision':2
		},
		{
			'fieldname': 'projection',
			'label': _('Projection'),
			'fieldtype': 'Float',
			'width': 100,
			'precision':2
		},
		{
			'fieldname': 'projection_rate',
			'label': _('Projection Rate'),
			'fieldtype': 'Currency',
			'width': 150
		},
		{
			'fieldname': 'live_projection',
			'label': _('Live Projection'),
			'fieldtype': 'Float',
			'width': 150
		},
		{
			'fieldname': 'live_projection_rate',
			'label': _('Live Projection Rate'),
			'fieldtype': 'Currency',
			'width': 150
		},
		{
			'fieldname': 'rate_type',
			'label': _('Rate Type'),
			'fieldtype': 'Data',
			'width': 150
		},
		{
			'fieldname': 'days_off_cat',
			'label': _('Days Of Category'),
			'fieldtype': 'Data',
			'width': 100,
			'default': ''
		},
	]
