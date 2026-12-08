import frappe
import pandas as pd
from frappe.utils import nowdate, add_to_date, cstr, cint, getdate
import datetime
import math
from one_fm.operations.doctype.employee_schedule.employee_schedule import get_post_filling_schedules


def get_workflow_state_select():
	"""SELECT fragment for Employee Schedule.workflow_state (WI-001694).

	workflow_state is a Custom Field that only exists once the Employee Schedule
	suspension workflow is installed. The roster must keep loading on a site where that
	has not happened, so the column is selected only when it is really there - otherwise
	the whole roster query would fail with "Unknown column 'workflow_state'".
	"""
	if "workflow_state" in frappe.db.get_table_columns("Employee Schedule"):
		return "es.workflow_state"

	return "NULL as workflow_state"


# Workflow states the Roster Matrix does not draw. Pending DSOT Approval is drawn in its own
# colour; background jobs still ignore it via employee_schedule.NOT_A_WORKED_SHIFT.
HIDDEN_FROM_ROSTER = ("Rejected",)


def get_schedule_state_filter():
	"""WHERE fragment that keeps those rows out of the Roster Matrix (WI-002437).

	Conditional on the column for the same reason get_workflow_state_select() is: it is a
	Custom Field the suspension workflow creates, and a site without it must still load
	the roster.

	The blank-availability half is not conditional - employee_availability is a real field
	on every site. No row here has one today; what it guards is that a schedule carrying
	no availability at all never renders as a shift cell (AC 1.5).
	"""
	clauses = ["ifnull(es.employee_availability, '') != ''"]

	if "workflow_state" in frappe.db.get_table_columns("Employee Schedule"):
		states = ", ".join(f"'{state}'" for state in HIDDEN_FROM_ROSTER)
		clauses.append(f"ifnull(es.workflow_state, '') not in ({states})")

	return " AND ".join(clauses)


def safe_value(val):
	"""Convert pandas NaN/NaT and other non-JSON-serializable values to None."""
	if val is None:
		return None
	if pd.isna(val):
		return None
	# Handle float NaN explicitly
	if isinstance(val, float) and math.isnan(val):
		return None
	# Handle timedelta objects
	if isinstance(val, pd.Timedelta):
		return str(val) if not pd.isna(val) else None
	# Handle datetime/date objects
	if isinstance(val, (datetime.datetime, datetime.date)):
		return str(val)
	return val


def sanitize_record(record):
	"""Apply safe_value to all values in a record dictionary."""
	return {k: safe_value(v) for k, v in record.items()}


def format_shift_time(value):
	"""Format an Operations Shift start/end TIME into an "HH:MM" string for the roster
	grid tooltip.

	The TIME column comes back from the DB as a (pandas) Timedelta. The roster
	front-end parses this field with moment(value, "HH:mm"); the raw Timedelta
	serializes as "0 days 06:00:00", which moment reads as hour 0 and renders as
	12:00 AM (the reported bug). Returning a clean "HH:MM" string makes moment parse
	it correctly. Returns None when there is no time, so the front-end falls back to
	start_datetime/end_datetime.
	"""
	if value is None or (not isinstance(value, str) and pd.isna(value)):
		return None
	try:
		total_seconds = int(pd.to_timedelta(value).total_seconds())
	except (ValueError, TypeError):
		return None
	total_seconds %= 24 * 60 * 60
	return f"{total_seconds // 3600:02d}:{(total_seconds % 3600) // 60:02d}"


# Python weekday() numbers: Friday = 4, Saturday = 5 (the only days a weekend reliever covers).
WEEKEND_RELIEVER_DAYS = (4, 5)


def is_relief_shift(schedule):
	"""Return 1 when an Employee Schedule row is a relief shift for the Staff Roster View, else 0.

	Only Working rows qualify (Day Off / Client Day Off never do). A Working row is relief when
	it is linked to an active (submitted) Rambo Assignment, or is a relieving schedule, or is a
	shift other than the employee's home shift worked by a Day Off reliever, or by a Weekend
	reliever on a Friday or Saturday. Pure: works on the row dict only, no queries.
	"""
	if schedule.get("employee_availability") != "Working":
		return 0

	# Annual leave relief has its own border (is_al_relief_shift).
	if cint(schedule.get("is_annual_leave_reliever")):
		return 0

	if schedule.get("active_rambo_assignment"):
		return 1

	if cint(schedule.get("is_relieving_schedule")):
		return 1

	if schedule.get("shift") == schedule.get("actual_shift"):
		return 0

	if cint(schedule.get("custom_is_reliever")):
		return 1

	if cint(schedule.get("custom_is_weekend_reliever")) and schedule.get("date"):
		if getdate(schedule.get("date")).weekday() in WEEKEND_RELIEVER_DAYS:
			return 1

	return 0


class PostMap():
	"""
		This class uses maps and list comprehensions to create the data structures to be returned to the front end.
		The general concept is to fetch all the data in one try and aggregate using maps.
	"""
	def __init__(self, start, end, operations_roles_list, filters):
		self.preformated_data,self.template = {},{}
		self.cur_date = None
		self.start = start
		self.date_range = pd.date_range(start=start,end=end)
		self.post_schedule_map,self.post_filled_map  = {},{}
		self.operations = operations_roles_list
		self.end = end
		self.abbrvs = {one.operations_role:one.post_abbrv for one in operations_roles_list}
		filters.update({'date':  ['between', (start, end)]})
		self.operation_roles = tuple([one.operations_role for one in operations_roles_list])
		self.post_filled_summary = []
		self.post_schedule_summary = []
		filters.update({'operations_role': ['in',self.operation_roles]})
		# WI-005258: count only the schedules that fill a post, by the same rule as the
		# Roster Post Actions checker. Counting every row read a man on leave, a Day Off or
		# a trainee as filling the post, so the board said over filled where the checker
		# said filled.
		self.post_filled_count = get_post_filling_schedules(filters, ["name", "employee", "date", "operations_role"])
		filters.update({"post_status": "Planned",'operations_role':['in',self.operation_roles]})
		filters.pop('operations_role')
		self.filters = filters
		self.post_schedule_count = frappe.db.get_all("Post Schedule", ['operations_role',"name", "date", "post"], filters, ignore_permissions=True)

		# Exclude planned schedules that belong to Inactive Operations Posts so the
		# post count reflects only active posts (e.g. a role with 2 active + 2 inactive
		# posts should count as 2, not 4).
		post_names = list({row.post for row in self.post_schedule_count if row.post})
		if post_names:
			inactive_posts = set(frappe.get_all(
				"Operations Post",
				filters={"name": ["in", post_names], "status": "Inactive"},
				pluck="name"
			))
			if inactive_posts:
				self.post_schedule_count = [row for row in self.post_schedule_count if row.post not in inactive_posts]

		self.start_mapping()

	def create_template(self,row):
		self.template[row.operations_role] = {"name":row.operations_role, "data":[]} 
		return

	def sort_post_schedule(self,each):
		#Create a map that uses the operations role as the key and list of entries as the value
		if self.post_schedule_map.get(each.operations_role):
			pass
		else:
			self.post_schedule_map[each.operations_role] = [one for one in self.post_schedule_count if one.operations_role == each.operations_role]
		return self.post_schedule_map

	def sort_post_filled(self,each):
		if self.post_filled_map.get(each.operations_role):
			pass
		else:
			self.post_filled_map[each.operations_role] = [one for one in self.post_filled_count if one.operations_role == each.operations_role]
		return self.post_filled_map

	def summarise_schedule_data(self,data):
		values = self.post_schedule_map[data]
		date_sum = sum(1 for i in values if frappe.utils.cstr(i.date) == self.cur_date)
		self.preformated_data
		return {'operations_role':data,'date':self.cur_date,'sche_count':date_sum}

	def summarise_post_data(self,data):
		values = self.post_filled_map[data]
		date_sum = sum(1 for i in values if frappe.utils.cstr(i.date) == self.cur_date)
		return {'operations_role':data,'date':self.cur_date,'post_count':date_sum}

	def create_part_result(self,row):

		if not self.preformated_data.get(row.get('operations_role')):
			self.preformated_data[row.get('operations_role')] = [row]
		else: 
			self.preformated_data[row.get('operations_role')].append(row)


	def create_second_section(self,row):
		highlight = "bggreen"
		role_name = row.get('operations_role')

		daily_values = self.preformated_data.get(role_name)  if self.preformated_data.get(role_name) else []
		cur_date_values = [i for i in daily_values if self.cur_date == i['date']]
		if not cur_date_values:
			row.update({'post_count':0})
		else:
			row.update(cur_date_values[0])
		row['abbr'] = self.abbrvs.get(role_name)
		if not row['abbr']:
			return
		row['count'] = cstr(row['sche_count'])+'/'+cstr(row['post_count'])
		if row['sche_count'] > row['post_count']:
			highlight = "bgyellow"
		if row['sche_count'] > row['post_count']:
			highlight = "bgred"
		row['highlight'] = highlight
		row['operations_role'] = row['abbr']

		if not self.template.get(role_name):
			self.template[role_name]["data"] = [row]
		else:
			self.template[role_name]["data"].append(row)


		return self.template

	def create_date_post_summary(self,date):
		self.cur_date = cstr(date).split(' ')[0]
		summary_data =  list(map(self.summarise_post_data, self.post_filled_map))
		list(map(self.create_part_result,summary_data))
		self.post_filled_summary.append(summary_data)

	def create_date_schedule_summary(self,date):
		self.cur_date = cstr(date).split(' ')[0]
		summary_schedule = list(map(self.summarise_schedule_data,self.post_schedule_map))
		list(map(self.create_second_section,summary_schedule))
		self.post_schedule_summary.append(summary_schedule)

	def switch_template_keys(self):
		final_list = []
		for key, value in self.template.items():
			abbr = self.abbrvs.get(key)
			value['full_name'] = key
			if abbr:
				value['name'] = abbr
			else:
				value['name'] = key
			final_list.append(value)
		self.template = final_list



	def start_mapping(self):
		list(map(self.sort_post_schedule,self.post_schedule_count))
		list(map(self.sort_post_filled,self.post_filled_count))
		list(map(self.create_template,self.operations))
		list(map(self.create_date_post_summary,self.date_range))
		list(map(self.create_date_schedule_summary,self.date_range))
		self.switch_template_keys()



class CreateMap:
	def __init__(self, start, end, employees, operations_role):
		# Store initialization parameters
		self.start = start
		self.end = end
		self.formated_rs = {}  # Final output: {employee_name: [daily_records]}
		self.employee_period_details = {}  # {employee_id: employee_metadata}
		self.date_range = pd.date_range(start=start, end=end)
		self.all_employees = employees
		self.employees = tuple()


		self.str_filter = f"es.date between '{self.start}' and '{self.end}'"
					
		# Prepare a tuple of employee IDs for SQL IN clause
		if len(employees) == 1:
			# Single employee: keep as tuple for SQL IN clause compatibility
			self.employees = f"('{employees[0].name}')"
		else:
			# Multiple employees: tuple of names
			self.employees = tuple(emp.name for emp in employees)

		# Fetch all relevant data in bulk from the database
		self.schedule_records_raw = frappe.db.sql(self.schedule_query(), as_dict=1) if self.employees else []
		self.attendance_records_raw = frappe.db.sql(self.attendance_query(), as_dict=1) if self.employees else []
		self.employee_records_raw = frappe.db.sql(self.employee_query(), as_dict=1) if self.employees else []

		# Build a mapping of employee metadata for quick access
		self.build_employee_details()

		# Process and merge all records into the final output format
		self.process_records()

	def schedule_query(self):
		# SQL to fetch all schedule records for selected employees and date range
		return f"""
			SELECT es.employee, es.employee_name, es.date, es.operations_role, es.post_abbrv,
				es.shift, es.start_datetime, es.end_datetime, es.roster_type, es.employee_availability,
				es.day_off_ot, es.project, es.site, emp.project as actual_project,
				emp.site as actual_site, emp.shift as actual_shift, es.event_location, es.client_event,
				es.on_the_job_training, es.reference_doctype, es.reference_docname, {get_workflow_state_select()},
				es.is_rambo_schedule, es.is_relieving_schedule, es.is_annual_leave_reliever, ra.name as active_rambo_assignment,
				emp.custom_is_reliever, emp.custom_is_weekend_reliever
			FROM `tabEmployee Schedule` es 
			JOIN `tabEmployee` emp
			ON es.employee = emp.name
			LEFT JOIN `tabRambo Assignment` ra
			ON ra.name = es.rambo_assignment AND ra.docstatus = 1
			WHERE {self.str_filter}
			AND es.employee IN {self.employees}
			AND {get_schedule_state_filter()}
			ORDER BY es.employee, es.date, es.roster_type ASC
		"""

	def attendance_query(self):
		# SQL to fetch all attendance records for selected employees and date range
		return f"""
			SELECT at.status, at.leave_type, at.leave_application, at.attendance_date, at.employee, at.roster_type,
				at.employee_name, at.operations_shift, osh.start_time, osh.end_time, at.day_off_ot,
				emp.shift as actual_shift
			FROM `tabAttendance` at 
			LEFT JOIN `tabOperations Shift` osh ON at.operations_shift = osh.name
			JOIN `tabEmployee` emp ON at.employee = emp.name
			WHERE at.employee IN {self.employees}
			AND at.attendance_date BETWEEN '{self.start}' AND '{self.end}'
			AND at.docstatus = 1
			ORDER BY at.employee, at.attendance_date, at.roster_type ASC
		"""

	def employee_query(self):
		# SQL to fetch employee metadata for selected employees
		return f"""
			SELECT name, employee_id, relieving_date, employee_name, day_off_category, number_of_days_off,
				custom_is_rambo_reliever
			FROM `tabEmployee`
			WHERE name IN {self.employees}
			AND shift_working = '1'
			ORDER BY employee_name
		"""

	def build_employee_details(self):
		# Populate employee_period_details with metadata for each employee
		for employee_row in self.employee_records_raw:
			self.employee_period_details[employee_row['name']] = employee_row

	def process_records(self):
		# Convert Frappe _dict objects to standard Python dicts for compatibility
		self.schedule_records_raw = [dict(record) for record in self.schedule_records_raw]
		self.attendance_records_raw = [dict(record) for record in self.attendance_records_raw]
		self.employee_records_raw = [dict(record) for record in self.employee_records_raw]

		# Normalize date and datetime fields to string for Pandas compatibility
		for schedule in self.schedule_records_raw:
			schedule['is_relief_shift'] = is_relief_shift(schedule)
			schedule['is_al_relief_shift'] = int(
				schedule.get('employee_availability') == "Working" and cint(schedule.get('is_annual_leave_reliever'))
			)
			if isinstance(schedule.get('date'), (datetime.date, datetime.datetime)):
				schedule['date'] = str(schedule['date'])
			if isinstance(schedule.get('start_datetime'), (datetime.date, datetime.datetime)):
				schedule['start_datetime'] = str(schedule['start_datetime'])
			if isinstance(schedule.get('end_datetime'), (datetime.date, datetime.datetime)):
				schedule['end_datetime'] = str(schedule['end_datetime'])

		for attendance in self.attendance_records_raw:
			if isinstance(attendance.get('attendance_date'), (datetime.date, datetime.datetime)):
				attendance['attendance_date'] = str(attendance['attendance_date'])
			# Optionally normalize start_time and end_time if needed

		# Convert raw lists to DataFrames for efficient grouping and merging
		df_schedules = pd.DataFrame(self.schedule_records_raw)
		df_attendance = pd.DataFrame(self.attendance_records_raw)

		# Prepare all combinations of employee and date to ensure no missing days
		employee_ids = [emp['name'] for emp in self.employee_records_raw]
		all_dates_str = [date.strftime('%Y-%m-%d') for date in self.date_range]
		employee_date_combinations = pd.MultiIndex.from_product(
			[employee_ids, all_dates_str], names=['employee', 'date']
		).to_frame(index=False)

		# Ensure date columns are strings for merging
		if not df_schedules.empty:
			df_schedules['date'] = df_schedules['date'].astype(str)
		if not df_attendance.empty:
			df_attendance['attendance_date'] = df_attendance['attendance_date'].astype(str)


		# Create an empty DataFrame with the expected columns for downstream merging
		grouped_schedules = pd.DataFrame(columns=['employee', 'date', 'schedule_records'])
		if not df_schedules.empty and all(col in df_schedules.columns for col in ['employee', 'date']):
			# Note: pandas 3.0.0 excludes grouping columns from apply by default
			# We explicitly add them back using group.name
			def collect_schedule_records(group):
				records = group.to_dict('records')
				employee, date = group.name
				for rec in records:
					rec['employee'] = employee
					rec['date'] = date
				return records
			
			grouped_schedules = (
				df_schedules.groupby(['employee', 'date'])
				.apply(collect_schedule_records, include_groups=False)
				.reset_index()
				.rename(columns={0: 'schedule_records'})
			)

		# Create an empty DataFrame with the expected columns for downstream merging
		grouped_attendance = pd.DataFrame(columns=['employee', 'date', 'attendance_records'])
		if not df_attendance.empty and all(col in df_attendance.columns for col in ['employee', 'attendance_date']):
			# Group attendance records by employee and date, collect as lists
			# Note: pandas 3.0.0 excludes grouping columns from apply by default
			# We explicitly add them back using group.name
			def collect_attendance_records(group):
				records = group.to_dict('records')
				employee, attendance_date = group.name
				for rec in records:
					rec['employee'] = employee
					rec['attendance_date'] = attendance_date
				return records
			
			grouped_attendance = (
				df_attendance.groupby(['employee', 'attendance_date'])
				.apply(collect_attendance_records, include_groups=False)
				.reset_index()
				.rename(columns={'attendance_date': 'date', 0: 'attendance_records'})
			)


		# Merge all employee-date combinations with grouped schedule and attendance data
		merged_records = (
			employee_date_combinations
			.merge(grouped_schedules, on=['employee', 'date'], how='left')
			.merge(grouped_attendance, on=['employee', 'date'], how='left')
		)

		# Replace missing schedule or attendance lists with empty lists
		merged_records['schedule_records'] = merged_records['schedule_records'].apply(
			lambda records: records if isinstance(records, list) else []
		)
		merged_records['attendance_records'] = merged_records['attendance_records'].apply(
			lambda records: records if isinstance(records, list) else []
		)

		# Build the final output dictionary: {employee_name: [list of daily records]}
		for employee_id in employee_ids:
			employee_name = self.employee_period_details[employee_id]['employee_name']
			self.formated_rs[employee_name] = {}
			employee_rows = merged_records[merged_records['employee'] == employee_id]
			for _, day_row in employee_rows.iterrows():
				daily_records = []
				# Add attendance records for the day
				for attendance in day_row['attendance_records']:
					# Find the corresponding schedule to fetch missing properties like event_location and datetimes
					matched_schedule = next(
						(s for s in day_row['schedule_records'] 
						 if s.get('roster_type') == attendance.get('roster_type') 
						 and s.get('day_off_ot') == attendance.get('day_off_ot')), 
						{}
					)

					attendance_entry = sanitize_record({
						'employee': attendance['employee'],
						'employee_name': attendance['employee_name'],
						'leave_application': attendance['leave_application'],
						'leave_type': attendance['leave_type'],
						'date': day_row['date'],
						'relieving_date': self.employee_period_details[employee_id].get('relieving_date'),
						'roster_type': attendance["roster_type"],
						'attendance': attendance['status'],
						'employee_availability': attendance['status'] if attendance['status'] == "Day Off" else "",
						'day_off_category': self.employee_period_details[employee_id].get('day_off_category'),
						'number_of_days_off': self.employee_period_details[employee_id].get('number_of_days_off'),
						'shift': attendance['operations_shift'] or matched_schedule.get('shift'),
						'employee_id': self.employee_period_details[employee_id].get('employee_id'),
						'start_time': format_shift_time(attendance['start_time']),
						'end_time': format_shift_time(attendance['end_time']),
						'start_datetime': matched_schedule.get('start_datetime'),
						'end_datetime': matched_schedule.get('end_datetime'),
						'event_location': matched_schedule.get('event_location'),
						'client_event': matched_schedule.get('client_event'),
						'project': matched_schedule.get('project'),
						'reference_doctype': matched_schedule.get('reference_doctype'),
						'reference_docname': matched_schedule.get('reference_docname'),
						'post_abbrv': matched_schedule.get('post_abbrv'),
						'day_off_ot': attendance['day_off_ot'],
						'actual_shift': attendance.get('actual_shift'),
						# Relief flag inherited from the matched schedule so the border survives attendance.
						'is_relief_shift': matched_schedule.get('is_relief_shift') or 0,
						'is_al_relief_shift': matched_schedule.get('is_al_relief_shift') or 0,
						# Rambo reliever flag so the roster grid can treat this row as a reliever (NR logic).
						'custom_is_rambo_reliever': self.employee_period_details[employee_id].get('custom_is_rambo_reliever')
					})
					daily_records.append(attendance_entry)
					
				if len(daily_records) == 0:
					# Add all schedule records (including both Basic and Over-Time)
					for schedule in day_row['schedule_records']:
						schedule_entry = schedule.copy()
						schedule_entry.update(self.employee_period_details[employee_id])
						daily_records.append(sanitize_record(schedule_entry))

				# If no records for the day, add a blank/default entry
				if not daily_records:
					blank_record = sanitize_record({
						'employee': self.employee_period_details[employee_id]['name'],
						'employee_id': self.employee_period_details[employee_id]['employee_id'],
						'employee_name': self.employee_period_details[employee_id]['employee_name'],
						'date': day_row['date'],
						'relieving_date': self.employee_period_details[employee_id]['relieving_date'],
						'day_off_category': self.employee_period_details[employee_id]['day_off_category'],
						'number_of_days_off': self.employee_period_details[employee_id]['number_of_days_off'],
						'custom_is_rambo_reliever': self.employee_period_details[employee_id].get('custom_is_rambo_reliever')
					})
					self.formated_rs[employee_name][day_row['date']] = [blank_record]
				else:
					self.formated_rs[employee_name][day_row['date']] = daily_records