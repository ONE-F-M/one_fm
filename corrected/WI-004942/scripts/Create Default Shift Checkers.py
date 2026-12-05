# Daily at 04:10: one Default Shift Checker per flagged employee, for two periods: tomorrow to the
# end of this month, and the whole of next month. Each period is checked three ways: normal
# employees scheduled outside their default shift, Day OFF Relievers and Weekend Relievers
# scheduled in their own shift. The count of schedule lines must exceed the threshold; a count
# exactly on the threshold is compliant. Day Off OT and annual-leave cover lines are not counted
# and not listed. repeat_count carries on from yesterday's checker for the same period.
# A new checker is created every day for an employee still flagged; yesterday's stays open.
# An employee that fails is logged and the run carries on.
# The map runs this inside the timer sweep, which stops after 5 minutes, so that pass only queues
# this same script on the long queue. The queued pass has in_background set and does the work.
if not task_data.get("in_background"):
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=3600,
		job_id="Create Default Shift Checkers",
		deduplicate=True,
		script_name="Create Default Shift Checkers",
	)
	result["queued"] = True
else:
	from frappe.query_builder.functions import Count

	getdate = frappe.utils.getdate
	add_days = frappe.utils.add_days
	nowdate = frappe.utils.nowdate
	add_months = frappe.utils.add_months
	get_first_day = frappe.utils.get_first_day
	get_last_day = frappe.utils.get_last_day

	def get_weekend_reliever_threshold(month_date):
		# 31-day month (Jan, Mar, May, Jul, Aug, Oct, Dec): 27. Any other month: 26.
		# This overrides the static weekend threshold in ONEFM General Setting.
		return 27 if get_last_day(getdate(month_date)).day == 31 else 26

	def counted_schedule_criterion(EmployeeSchedule):
		# Authorised Day Off OT and annual-leave cover are not evidence of a mis-allocated shift.
		# Shared by the count and the listed dates so the two always agree.
		return (EmployeeSchedule.day_off_ot == 0) & (EmployeeSchedule.is_annual_leave_reliever == 0)

	def get_shift_assignments(employee_id, shift_condition, start_date, end_date, EmployeeSchedule):
		records = (
			frappe.qb.from_(EmployeeSchedule)
			.select(EmployeeSchedule.shift, EmployeeSchedule.date)
			.where(
				(EmployeeSchedule.employee == employee_id)
				& shift_condition
				& (EmployeeSchedule.employee_availability == "Working")
				& (EmployeeSchedule.roster_type == "Basic")
				& counted_schedule_criterion(EmployeeSchedule)
				& EmployeeSchedule.date.between(start_date, end_date)
			)
		).run(as_dict=True)

		grouped = {}
		for row in records:
			date_str = row["date"].strftime("%Y-%m-%d") if hasattr(row["date"], "strftime") else str(row["date"])
			entry = grouped.setdefault(row["shift"], {"dates": [], "count": 0})
			entry["dates"].append(date_str)
			entry["count"] += 1

		for entry in grouped.values():
			entry["dates"] = ", ".join(entry["dates"])

		return grouped

	def create_checker(start_date, end_date, is_day_off_reliever=False, is_weekend_reliever=False):
		# Creates the Default Shift Checker records for normal employees or for relievers.
		# Returns (created, errors).
		Employee = frappe.qb.DocType("Employee")
		EmployeeSchedule = frappe.qb.DocType("Employee Schedule")
		Project = frappe.qb.DocType("Project")

		is_reliever = is_day_off_reliever or is_weekend_reliever

		threshold_field = "default_shift_checker_threshold"
		if is_day_off_reliever:
			threshold_field = "day_off_reliever_default_shift_checker_threshold"
		elif is_weekend_reliever:
			threshold_field = "weekend_reliever_default_shift_checker_threshold"

		threshold = frappe.db.get_single_value("ONEFM General Setting", threshold_field) or 0

		# Weekend Relievers: the static setting is overridden by the days in the month.
		if is_weekend_reliever:
			threshold = get_weekend_reliever_threshold(start_date)
		child_table_field_name = "reliever_assigned_to_the_same_shift" if is_reliever else "assigned_shifts_outside_default_shift"

		conditions = (
			(Employee.status == "Active")
			& (Employee.shift_working == 1)
			& (Employee.shift.isnotnull())
			& (EmployeeSchedule.employee_availability == "Working")
			& (EmployeeSchedule.roster_type == "Basic")
			& counted_schedule_criterion(EmployeeSchedule)
			& (EmployeeSchedule.date.between(start_date, end_date))
			& (Project.custom_exclude_from_default_shift_checker != 1)
		)

		if is_reliever:
			conditions &= (EmployeeSchedule.shift == Employee.shift)
		else:
			conditions &= (EmployeeSchedule.shift != Employee.shift)

		if is_day_off_reliever:
			conditions &= (Employee.custom_is_reliever == 1)
		elif is_weekend_reliever:
			conditions &= (Employee.custom_is_weekend_reliever == 1)
		else:
			conditions &= ((Employee.custom_is_reliever == 0) & (Employee.custom_is_weekend_reliever == 0))

		query = (
			frappe.qb.from_(Employee)
			.join(EmployeeSchedule).on(Employee.name == EmployeeSchedule.employee)
			.left_join(Project).on(Employee.project == Project.name)
			.select(
				Employee.name.as_("employee"),
				Employee.shift.as_("default_shift"),
				Employee.site.as_("default_site"),
			)
			.where(conditions)
			.groupby(Employee.name)
			# The count must exceed the threshold; a month exactly on the limit is compliant.
			.having(Count(EmployeeSchedule.shift) > threshold)
		)

		created = 0
		errors = 0
		for employee in query.run(as_dict=True):
			try:
				# A start date in the current month carries on from yesterday's checker (which started
				# the day before); next month's checker always starts on the 1st.
				if getdate(start_date).month == getdate(nowdate()).month and getdate(start_date).year == getdate(nowdate()).year:
					previous_start = add_days(start_date, -1)
				else:
					previous_start = get_first_day(start_date)
				yesterday_repeat_count = frappe.db.get_value(
					"Default Shift Checker",
					{
						"employee": employee.employee,
						"start_date": previous_start,
						"creation": ["between", [add_days(nowdate(), -1), nowdate()]],
					},
					["repeat_count"],
				)

				doc = frappe.new_doc("Default Shift Checker")
				doc.employee = employee.employee
				doc.start_date = start_date
				doc.end_date = end_date
				doc.repeat_count = (yesterday_repeat_count or 0) + 1
				doc.site_supervisor = frappe.db.get_value("Operations Site", employee.default_site, "site_supervisor")

				if is_reliever:
					shift_condition = (EmployeeSchedule.shift == employee.default_shift)
				else:
					shift_condition = (EmployeeSchedule.shift != employee.default_shift)
				shifts = get_shift_assignments(employee.employee, shift_condition, start_date, end_date, EmployeeSchedule)

				count = 0
				for shift_name, data in shifts.items():
					count += data["count"]
					doc.append(child_table_field_name, {
						"operations_shift": shift_name,
						"schedule_dates": data["dates"],
						"count": data["count"],
					})

				if is_day_off_reliever:
					doc.is_day_off_reliever = 1
					doc.comment = f"The Day OFF Reliever is scheduled for {count} day(s) in the same shift. Either re-assign the excess days to a different shift or if the current assignment is long-term, remove the employee from the Day OFF Reliever role."
				elif is_weekend_reliever:
					doc.is_weekend_reliever = 1
					doc.comment = f"The Weekend Reliever is scheduled for {count} day(s) in the same shift. Either re-assign the excess days to a different shift or if the current assignment is long-term, remove the employee from the Weekend Reliever role."
				else:
					doc.comment = f"Shift Mismatch: Employee is scheduled {count} day(s) outside their defined default shift allocation. Either relocate the shift to match the employee's default shift allocation or update the employee's default shift allocation."

				doc.insert()
				created += 1
			except Exception as e:
				frappe.log_error(title="Default Shift Checker Error", message=str(e))
				errors += 1
		return created, errors

	tomorrow = add_days(getdate(), 1)
	next_month = add_months(tomorrow, 1)
	durations = [
		(tomorrow, get_last_day(tomorrow)),
		(get_first_day(next_month), get_last_day(next_month)),
	]

	created = 0
	errors = 0
	for start_date, end_date in durations:
		# Normal employees, then Day OFF Relievers, then Weekend Relievers.
		for kwargs in ({}, {"is_day_off_reliever": True}, {"is_weekend_reliever": True}):
			period_created, period_errors = create_checker(start_date, end_date, **kwargs)
			created += period_created
			errors += period_errors

	result["checkers_created"] = created
	result["errors"] = errors
