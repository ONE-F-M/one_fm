import pandas as pd
import json
from distutils.util import strtobool
from collections import defaultdict
from pandas.core.indexes.datetimes import date_range
from datetime import datetime, timedelta, date
from functools import reduce
from operator import and_

import frappe
from frappe import _
from frappe.utils import (
	nowdate, add_to_date, cstr, cint, getdate, now, today, add_days, add_months,
	get_first_day, get_last_day, date_diff, get_last_day
)
from frappe.query_builder import DocType, Order

from one_fm.one_fm.page.roster.employee_map  import CreateMap, PostMap
from one_fm.api.v1.utils import response



@frappe.whitelist(allow_guest=True)
def get_staff(assigned=1, employee_id=None, employee_name=None, company=None, project=None, site=None, shift=None, department=None, designation=None):
	date = cstr(add_to_date(nowdate(), days=1))
	conds = "and shift_working = 1 "
	cond_values = []

	# Filters come straight from the client, so every one is bound as a parameter
	# rather than interpolated into the statement.
	for fieldname, value in (
		("emp.employee_name", employee_name),
		("emp.department", department),
		("emp.designation", designation),
		("emp.company", company),
		("emp.project", project),
		("emp.site", site),
		("emp.name", shift),
	):
		if value:
			conds += f"and {fieldname}=%s "
			cond_values.append(value)

	if not cint(assigned):
		data = frappe.db.sql("""
			select
				distinct emp.name, emp.employee_id, emp.employee_name, emp.image, emp.one_fm_nationality as nationality, usr.mobile_no, usr.name as email, emp.designation, emp.department, emp.project
			from `tabEmployee` as emp, `tabUser` as usr
			where
			emp.project is NULL
			and emp.site is NULL
			and emp.shift is NULL
			and emp.user_id=usr.name
			{conds}
		""".format(date=date, conds=conds), values=cond_values, as_dict=1)
		return data

	data = frappe.db.sql("""
		select
			distinct emp.name, emp.employee_id, emp.employee_name, emp.image, emp.one_fm_nationality as nationality,
		   usr.mobile_no, usr.name as email, emp.designation, emp.department, emp.shift, emp.site,
		 emp.project,opsite.site_supervisor_name as site_supervisor,opshift.supervisor_name as shift_supervisor, emp.custom_operations_role_allocation, emp.custom_is_reliever, emp.custom_is_weekend_reliever
		from `tabEmployee` as emp, `tabUser` as usr,`tabOperations Shift` as opshift,`tabOperations Site` as opsite
		where
		emp.project is not NULL
		and emp.site is not NULL
		and emp.shift is not NULL
		and emp.user_id=usr.name
		and emp.shift = opshift.name
		and emp.site = opsite.name
		{conds}
	""".format(date=date, conds=conds), values=cond_values, as_dict=1)
	return data

@frappe.whitelist(allow_guest=True)
def get_staff_filters_data():
	company = frappe.get_list("Company", limit_page_length=9999, order_by="name asc")
	projects = frappe.get_list("Project", limit_page_length=9999, order_by="name asc")
	sites = frappe.get_list("Operations Site", limit_page_length=9999, order_by="name asc")
	shifts = frappe.get_list("Operations Shift", limit_page_length=9999, order_by="name asc")
	departments = frappe.get_list("Department", limit_page_length=9999, order_by="name asc")
	designations = frappe.get_list("Designation", limit_page_length=9999, order_by="name asc")

	return {
		"company": company,
		"projects": projects,
		"sites": sites,
		"shifts": shifts,
		"departments": departments,
		"designations": designations
	}


def build_employee_filters(Employee, start_date, end_date, employee_search_id, employee_search_name, project, site, shift, department, is_reliever, operations_role, designation):
	filter_params = []
	filter_params.append((Employee.status.isin(["Active", "Vacation"]) | ((Employee.status == "Left") &  (Employee.relieving_date.between(start_date, end_date)))))
	filter_params.append(Employee.shift_working == 1)
	filter_params.append(Employee.attendance_by_timesheet == 0)

	if employee_search_id: filter_params.append(Employee.employee_id == employee_search_id),
	if employee_search_name: filter_params.append(Employee.employee_name.like(f"%{employee_search_name}%" if employee_search_name else None)),
	if is_reliever: filter_params.append(Employee.custom_is_reliever == strtobool(is_reliever) if is_reliever else 0),
	if project: filter_params.append(Employee.project == project),
	if site: filter_params.append(Employee.site == site),
	if shift: filter_params.append(Employee.shift == shift),
	if department: filter_params.append(Employee.department == department),
	if operations_role: filter_params.append(Employee.custom_operations_role_allocation == operations_role),
	if designation: filter_params.append(Employee.designation == designation)

	return combine_filters(filter_params)


def build_employee_schedule_filters(EmployeeSchedule, start_date, end_date, employee_search_name, project, site, shift, department, operations_role, event_location=None):
	filter_params = []

	if start_date and end_date: filter_params.append(EmployeeSchedule.date.between(start_date, end_date)),
	if employee_search_name: filter_params.append(EmployeeSchedule.employee_name.like(f"%{employee_search_name}%" if employee_search_name else None)),
	if project: filter_params.append(EmployeeSchedule.project == project),
	if site: filter_params.append(EmployeeSchedule.site == site),
	if shift: filter_params.append(EmployeeSchedule.shift == shift),
	if department: filter_params.append(EmployeeSchedule.department == department),
	if operations_role: filter_params.append(EmployeeSchedule.operations_role == operations_role),
	if event_location: filter_params.append(EmployeeSchedule.event_location == event_location),

	return combine_filters(filter_params)

def get_post_schedule_filters(start_date, end_date, project, site, shift, operations_role):
	# Define all possible filters and their values
	filter_params = {
		"date": ["between", (start_date, end_date)],
		"project": project,
		"site": site,
		"shift": shift,
		"operations_role": operations_role,
	}

	# Build the dictionary with only the keys that have a value
	post_schedule_filters = {k: v for k, v in filter_params.items() if v is not None and v !=""}
	return post_schedule_filters


# Combine filters using reduce and and_ (only if filters are present)
def combine_filters(filters):
	return reduce(and_, filters) if filters else None


def get_employees_for_roster_view(start_date, end_date, employee_search_id=None, employee_search_name=None,
	project=None, site=None, shift=None, department=None, operations_role=None, designation=None,
	reliever=False, event_location=None):
	try:
		Employee = DocType("Employee")
		employee_filters = build_employee_filters(Employee, start_date, end_date, employee_search_id, employee_search_name, project, site, shift, department, reliever, operations_role, designation)

		# Employee query
		employee_query = (
			frappe.qb
			.from_(Employee)
			.select(Employee.name, Employee.employee_name)
		)

		if employee_filters:
			employee_query = employee_query.where(employee_filters)

		if reliever or employee_search_id or employee_search_name or designation or department:
			employees = frappe.db.sql(employee_query, as_dict=True)
			return employees

		EmployeeSchedule = DocType("Employee Schedule")
		employee_schedule_filters = build_employee_schedule_filters(EmployeeSchedule, start_date, end_date, employee_search_name, project, site, shift, department, operations_role, event_location)

		# Employee Schedule query (get employee field as name)
		schedule_query = (
			frappe.qb
			.from_(EmployeeSchedule)
			.select(EmployeeSchedule.employee.as_("name"), EmployeeSchedule.employee_name)
		)
		if employee_schedule_filters:
			schedule_query = schedule_query.where(employee_schedule_filters)

		# When event_location is set, the Employee table has no matching field,
		# so we skip the UNION and query only Employee Schedule records.
		if event_location:
			schedule_only_query = (
				frappe.qb
				.from_(schedule_query.as_("es_only"))
				.select("name", "employee_name")
				.distinct()
				.orderby("employee_name", order=Order.asc)
			)
			employees = frappe.db.sql(schedule_only_query, as_dict=True)
			return employees

		# Combine both queries using UNION (no need for .distinct(), UNION removes duplicates)
		# combined_query = employee_query.union(schedule_query).orderby("employee_name", order=Order.asc)

		combined_query = (
            frappe.qb
            .from_(
                employee_query.union_all(schedule_query).as_("combined")
            )
            .select("name", "employee_name")
            .distinct()
            .orderby("employee_name", order=Order.asc)
        )
		# Execute the query
		employees = frappe.db.sql(combined_query, as_dict=True)
		return employees
	except Exception as e:
		frappe.log_error(title="Employees for Roster View", message=frappe.get_traceback())


@frappe.whitelist()
def get_event_locations():
	"""Fetch distinct event_location values from Client Event for the filter dropdown."""
	return frappe.get_all(
		"Client Event",
		filters={"event_location": ["is", "set"]},
		fields=["distinct event_location as event_location"],
		order_by="event_location asc"
	)


@frappe.whitelist()
def get_roster_view(start_date, end_date, employee_search_id=None, employee_search_name=None,
	project=None, site=None, shift=None, department=None, operations_role=None, designation=None,
	reliever=False, event_location=None, limit_start=0, limit_page_length=9999):
	try:
		limit_start = cint(limit_start)
		limit_page_length = cint(limit_page_length)
		master_data = {}
		employees = get_employees_for_roster_view(start_date, end_date, employee_search_id, employee_search_name, project,
			site, shift, department, operations_role, designation, reliever, event_location)
		master_data["total"] = len(employees)
		employees = employees[limit_start:limit_start + limit_page_length]

		# The following section creates a iterable that uses the employee name and id as keys and groups  the  employee data fetched in previous queries
		new_map=CreateMap(start=start_date, end=end_date, employees=employees, operations_role=operations_role)
		master_data["employees_data"] = new_map.formated_rs


		#----------------- Get Operations Role count and check fill status -------------------#
		# Skip PostMap when event_location is active without project/site/shift — Client Event
		# assignments aren't managed through Post Schedules, so this data is irrelevant.
		if event_location and not (project or site or shift):
			master_data["operations_roles_data"] = []
		else:
			post_schedule_filters = get_post_schedule_filters(start_date, end_date, project, site, shift, operations_role)
			operations_roles = frappe.get_all("Post Schedule", post_schedule_filters, ["distinct operations_role", "post_abbrv"])

			# Exclude Inactive Operations Roles so they don't appear in the roster.
			role_names = [row.operations_role for row in operations_roles if row.operations_role]
			if role_names:
				active_roles = set(frappe.get_all(
					"Operations Role",
					filters={"name": ["in", role_names], "status": "Active"},
					pluck="name"
				))
				operations_roles = [row for row in operations_roles if row.operations_role in active_roles]

			post_map_filters = {}
			if project:
				post_map_filters["project"] = project
			if site:
				post_map_filters["site"] = site
			if shift:
				post_map_filters["shift"] = shift

			post_map = PostMap(start=start_date, end=end_date, operations_roles_list=operations_roles, filters=post_map_filters)
			master_data["operations_roles_data"] = post_map.template

		response("Success", 200, master_data)
	except Exception as e:
		frappe.log_error(title="get_roster_view Error", message=frappe.get_traceback())
		return response("Server Error", 500, None, str(frappe.get_traceback()))


@frappe.whitelist(allow_guest=True)
def get_post_view(start_date, end_date,  project=None, site=None, shift=None, operations_role=None, active_posts=1, limit_start=0, limit_page_length=100):

	user, user_roles, user_employee = get_current_user_details()
	if "Operations Manager" not in user_roles and "Projects Manager" not in user_roles and "Site Supervisor" not in user_roles:
		frappe.throw(_("Insufficient permissions for Post View."))

	filters, master_data, post_data = {}, {}, {}
	if project:
		filters.update({"project": project})
	if site:
		filters.update({"site": site})
	if shift:
		filters.update({"site_shift": shift})
	if operations_role:
		filters.update({"post_template": operations_role})

	post_total = frappe.db.count("Operations Post", filters)

	post_filters = dict(filters)
	post_filters.update(dict(status="Active"))

	post_list = frappe.db.get_list("Operations Post", post_filters, "name", order_by="name asc", limit_start=limit_start, limit_page_length=limit_page_length)
	fields = ["name", "post", "operations_role","date", "post_status", "site", "shift", "project"]

	filters.pop("post_template", None)
	filters.pop("site_shift", None)

	if operations_role:
		filters["operations_role"] = operations_role
	if shift:
		filters["shift"] = shift

	post_names = [p["name"] for p in post_list]
	if not post_names:
		master_data.update({"post_data": {}, "total": post_total})
		return master_data

	filters["date"] = ["between", (start_date, end_date)]
	filters["post"] = ["in", post_names]

	# Fetch all schedules for all posts in one query
	all_schedules = frappe.db.get_list(
		"Post Schedule",
		filters,
		fields,
		order_by="date asc, post asc"
	)


	schedule_lookup = defaultdict(dict)
	for sch in all_schedules:
		# Use string date for consistent comparison
		schedule_lookup[sch["post"]][str(sch["date"])] = sch

	# Precompute date range as strings
	date_range_pd = pd.date_range(start=start_date, end=end_date)
	date_range_str = [str(d.date()) for d in date_range_pd]


	for post in post_list:
		key = post["name"]
		schedule_list = []
		for date_str_iter in date_range_str:
			schedule = schedule_lookup[key].get(date_str_iter)
			if not schedule:
				schedule = {
					"post": key,
					"date": date_str_iter
				}
			schedule_list.append(schedule)
		post_data[key] = schedule_list

	master_data.update({"post_data": post_data, "total": post_total})
	return master_data


@frappe.whitelist()
def get_filtered_operations_role(doctype, txt, searchfield, start, page_len, filters):
	shift = filters.get("shift")
	return frappe.db.sql("""
		select distinct name
		from `tabOperations Role`
		where shift="{shift}" AND status = "Active"
	""".format(shift=shift))


def get_current_user_details():
	user = frappe.session.user
	user_roles = frappe.get_roles(user)
	user_employee = frappe.get_value("Employee", {"user_id": user}, ["name", "employee_id", "employee_name", "image", "enrolled", "designation"], as_dict=1)
	return user, user_roles, user_employee


# WI-001692: roles that keep roster edit rights on a Helpdesk-managed Operations Site.
# Operations Manager and System Manager are retained because the Operations Manager is
# the role that enables the flag in the first place.
HELPDESK_MANAGED_ROSTER_EDIT_ROLES = {
	"Helpdesk Operator",
	"Helpdesk Supervisor",
	"Operations Manager",
	"System Manager",
}


def is_site_roster_read_only(site):
	"""Whether the current user may only read the roster of `site` (WI-001692)."""
	if not site:
		return False
	if not frappe.db.get_value("Operations Site", site, "is_managed_by_helpdesk"):
		return False

	return not (HELPDESK_MANAGED_ROSTER_EDIT_ROLES & set(frappe.get_roles()))


def check_site_roster_permission(site):
	"""WI-001692: gate roster edits on a Helpdesk-managed Operations Site.

	No-op for sites that are not managed by the Helpdesk (standard behaviour
	unchanged). For a managed site, only Helpdesk/Operations roles may edit;
	everyone else (e.g. the site's own Site Supervisor) is read-only.
	"""
	if not is_site_roster_read_only(site):
		return

	frappe.throw(
		_("This site's roster is managed by the Helpdesk and is read-only for your role."),
		title=_("Read-Only Roster"),
	)


def get_employee_roster_sites(employees, key="employee"):
	"""Distinct sites whose rosters a payload of employees touches.

	Resolved in two queries regardless of payload size: an employee's own site, falling
	back to the site of their allocated shift. `key` is the field naming the employee in
	each row ("employee" for roster actions, "name" for Employee record updates).
	"""
	names = set()
	for row in employees or []:
		name = row.get(key) if isinstance(row, dict) else row
		if name:
			names.add(name)

	if not names:
		return set()

	rows = frappe.get_all(
		"Employee", filters={"name": ["in", list(names)]}, fields=["name", "site", "shift"]
	)
	sites = {row.site for row in rows if row.site}

	shifts = list({row.shift for row in rows if not row.site and row.shift})
	if shifts:
		sites |= {
			row.site
			for row in frappe.get_all(
				"Operations Shift", filters={"name": ["in", shifts]}, fields=["site"]
			)
			if row.site
		}

	return sites


def check_employee_roster_permission(employees, key="employee"):
	"""WI-001692: gate a roster action that targets employees rather than one shift.

	Every distinct site in the payload is checked, so a bulk action spanning sites cannot
	slip a Helpdesk-managed site through alongside an unmanaged one.
	"""
	for site in get_employee_roster_sites(employees, key=key):
		check_site_roster_permission(site)


@frappe.whitelist()
def is_roster_read_only(site: str = None) -> bool:
	"""Read-only state of a site's roster for the current user (WI-001692).

	Used by the Roster page to disable the action buttons. The server-side gate on each
	write remains the authority; this only keeps the UI honest.
	"""
	return is_site_roster_read_only(site)


@frappe.whitelist()
def schedule_overtime(employees, shift, operations_role,start_date,end_date=None, selected_days_only=0,project_end_date=None):
	try:
		check_site_roster_permission(frappe.db.get_value("Operations Shift", shift, "site"))
		run_roster_action("Schedule Overtime", {
			"employees": employees, "shift": shift, "operations_role": operations_role, "start_date": start_date,
			"end_date": end_date, "selected_days_only": selected_days_only, "project_end_date": project_end_date,
		})
		update_roster(key="roster_view")
		response("success", 200, {"message":"Successfully scheduled overtime for employees"})
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(message=frappe.get_traceback(), title="Schedule Overtime")
		response("error", 200, None, str(e))


@frappe.whitelist()
def schedule_staff(employees, shift, operations_role, otRoster, start_date, project_end_date, keep_days_off=0, keep_days_off_ot=0, day_off_ot=None, end_date=None, selected_days_only=0):
	try:
		check_site_roster_permission(frappe.db.get_value("Operations Shift", shift, "site"))
		run_roster_action("Schedule Staff", {
			"employees": employees, "shift": shift, "operations_role": operations_role, "otRoster": otRoster,
			"start_date": start_date, "project_end_date": project_end_date, "keep_days_off": keep_days_off,
			"keep_days_off_ot": keep_days_off_ot, "day_off_ot": day_off_ot, "end_date": end_date,
			"selected_days_only": selected_days_only,
		})
		update_roster(key="roster_view")
		response("success", 200, {"message":"Successfully rostered employees"})
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(message=frappe.get_traceback(), title="Schedule Roster")
		response("error", 200, None, str(e))

@frappe.whitelist()
def update_others_schedule(employees: str, day_off_ot: int, category: str):
	"""Set Day Off OT on Client Event or On-the-job Training schedules, all or none."""
	try:
		user, user_roles, user_employee = get_current_user_details()
		allowed_roles = {"Operations Manager", "Projects Manager", "Site Supervisor", "Shift Manager", "Shift Supervisor"}
		if not allowed_roles.intersection(set(user_roles)):
			frappe.throw(_("Insufficient permissions to update schedule."))

		employees_list = json.loads(employees)
		if not employees_list:
			frappe.throw(_("No employees selected."))

		check_employee_roster_permission(employees_list)

		result = run_roster_action("Others", {"employees": employees, "day_off_ot": day_off_ot, "category": category})
		update_roster(key="roster_view")

		response("success", 200, {
			"message": f"Successfully updated Day Off OT for {cint(result.get('updated_count'))} schedule(s)."
		})
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(message=frappe.get_traceback(), title="Update Others Schedule")
		response("error", 200, None, str(e))

def update_roster(key):
	frappe.publish_realtime(key, "Success")


ROSTER_GENERATOR_MODEL = "Employee Schedule Generator - v1"


def run_roster_action(request_kind, data):
	"""Run one Roster page action as an instance of the generator map and return its final task data.

	The map runs inside this request. A refused request raises, and the caller rolls back so
	neither the schedules nor the instance are kept. The result is the data of the last
	completed task of this instance (BPMN Activity Log).
	"""
	from processa.processa_engine.instances.starting import start_process

	try:
		started = start_process(ROSTER_GENERATOR_MODEL, initial_data=frappe.as_json({**data, "request_kind": request_kind}))
	except Exception:
		# A script re-throws a refusal as a plain ValidationError, which queues the same message twice.
		seen = set()
		frappe.local.message_log = [
			m for m in frappe.local.message_log
			if not (m.get("message") in seen or seen.add(m.get("message")))
		]
		raise
	log = frappe.get_all(
		"BPMN Activity Log",
		filters={"instance": started["instance"], "action": "Completed"},
		fields=["data"],
		order_by="creation desc",
		limit=1,
	)
	return frappe._dict(frappe.parse_json(log[0].data) or {}) if log else frappe._dict()


def update_employee_shift(employees, shift, owner, creation):
	"""Update employee assignment"""

	site, project = frappe.get_value("Operations Shift", shift, ["site", "project"])

	if not isinstance(employees, list):
		employees = [emp.get("employee") for emp in employees if emp.get("employee")]


	employees_data = frappe.db.get_list("Employee", filters={"name": ["IN", employees]}, fields=["name", "employee_name", "employee_id", "project", "site", "shift"])
	unmatched_record = {}
	matched_record = []
	no_shift_assigned = []
	for emp in employees_data:
		if emp.project and emp.project != project or emp.site and emp.site != site or emp.shift and emp.shift != shift:
			unmatched_record[emp.name] = emp
		elif emp.project == project and emp.site == site and emp.shift == shift:
			matched_record.append(emp.name)
		else:
			no_shift_assigned.append(emp.name)


	# start with unmatched
	if unmatched_record:
		query = """
			INSERT INTO `tabAdditional Shift Assignment` (`name`, `employee`, `employee_name`, `employee_id`, `site`, `shift`, `project`, `owner`, `modified_by`, `creation`, `modified`)
			VALUES
		"""
		query_values_asa = []
		query_params_asa = []
		for k, emp_asa in unmatched_record.items():
			# Bound parameters, not interpolation: employee names may contain apostrophes.
			query_values_asa.append("(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)")
			query_params_asa.extend([
				f"{emp_asa.name}|{shift}", emp_asa.name, emp_asa.employee_name, emp_asa.employee_id,
				site, shift, project, owner, owner, creation, creation,
			])

		if query_values_asa:
			query += ",\n".join(query_values_asa)
			query += """
				ON DUPLICATE KEY UPDATE
				project = VALUES(project),
				site = VALUES(site),
				shift = VALUES(shift),
				modified_by = VALUES(modified_by),
				modified = VALUES(modified)
			"""
			frappe.db.sql(query, values=query_params_asa)

	if matched_record:
		frappe.db.delete("Additional Shift Assignment", {
			"employee": ["IN", matched_record]
		})

	if no_shift_assigned:
		for employee_name_iter2 in no_shift_assigned:
			""" This function updates the employee project, site and shift in the employee doctype """
			frappe.db.set_value("Employee", employee_name_iter2, {"project":project, "site":site, "shift":shift})

	frappe.db.commit()


@frappe.whitelist()
def unschedule_staff(employees, roster_type, start_date=None, end_date=None, never_end=0, selected_days_only=0):
	try:
		check_employee_roster_permission(json.loads(employees))
		run_roster_action("Unschedule", {
			"employees": employees, "roster_type": roster_type, "start_date": start_date, "end_date": end_date,
			"never_end": never_end, "selected_days_only": selected_days_only,
		})
		update_roster(key="roster_view")
		response("Success", 200, {"message":"Staff(s) unscheduled successfully"})
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(message=frappe.get_traceback(), title="Unschedule Staff")
		response("Error", 200, None, str(e))


@frappe.whitelist()
def edit_post(posts, values):

	user, user_roles, user_employee = get_current_user_details()

	if "Operations Manager" not in user_roles and "Projects Manager" not in user_roles:
		frappe.throw(_("Insufficient permissions to Edit Post."))

	args = frappe._dict(json.loads(values))

	if args.post_status == "Plan Post":
		if args.plan_end_date and cint(args.project_end_date):
			frappe.throw(_("Cannot set both project end date and custom end date!"))

		if not args.plan_end_date and not cint(args.project_end_date) and not cint(args.selected_days_only):
			frappe.throw(_("Please set an end date!"))

		plan_post(posts, args)
		return response("Success", 200, {"message": "Post Planned Successfully"})

	elif args.post_status == "Cancel Post":
		if args.cancel_end_date and cint(args.project_end_date):
			frappe.throw(_("Cannot set both project end date and custom end date!"))

		if not args.cancel_end_date and not cint(args.project_end_date):
			frappe.throw(_("Please set an end date!"))

		frappe.enqueue(cancel_post,posts=posts, args=args, is_async=True, queue="long", at_front=True, timeout=3600)

	elif args.post_status == "Suspend Post":
		if args.suspend_to_date and cint(args.project_end_date):
			frappe.throw(_("Cannot set both project end date and custom end date!"))

		if not args.suspend_to_date and not cint(args.project_end_date):
			frappe.throw(_("Please set an end date!"))

		frappe.enqueue(suspend_post, posts=posts, args=args, is_async=True, queue="long", at_front=True, timeout=3600)

	elif args.post_status == "Post Off":
		if args.repeat_till and cint(args.project_end_date):
			frappe.throw(_("Cannot set both project end date and custom end date!"))

		if args.repeat not in ["Does not repeat", "Selected Days Only"] and not args.repeat_till and not cint(args.project_end_date):
			frappe.throw(_("Please set an end date!"))

		if args.repeat == "Does not repeat" and cint(args.project_end_date):
			frappe.throw(_("Cannot set both project end date and choose 'Does not repeat' option!"))

		post_off(posts=posts, args=args)
		return response("Success", 200, {"message": "Post Off Marked Successfully"})
	
	elif args.post_status == "Client Post Off":
		if args.repeat_till and cint(args.project_end_date):
			frappe.throw(_("Cannot set both project end date and custom end date!"))
		
		if args.repeat not in ["Does not repeat", "Selected Days Only"] and not args.repeat_till and not cint(args.project_end_date):
			frappe.throw(_("Please set an end date!"))
		
		if args.repeat == "Does not repeat" and cint(args.project_end_date):
			frappe.throw(_("Cannot set both project end date and choose 'Does not repeat' option!"))
		
		client_post_off(posts, args)
		return response("Success", 200, {"message": "Client Post Off Marked Successfully"})

	frappe.enqueue(update_roster, key="staff_view", is_async=True, queue="long", timeout=3600)
	return response("Success", 200, {"message": "Your request is being processed in the background."})


def client_post_off(posts, args):
    """ This function sets the post status to Client Post Off by updating existing records """
    
    posts_list = json.loads(posts)
    
    # Extract unique posts
    unique_posts_list = list(set(post["post"] for post in posts_list))
    
    # Post wise dates mapping
    post_wise_dates = defaultdict(list)
    for post in posts_list:
        post_wise_dates[post["post"]].append(pd.to_datetime(post["date"]))
    
    # Fetch all projects linked to posts
    post_projects = get_post_porjects(unique_posts_list)
    
    # Use the same end date logic as post_off
    end_date_val = get_post_schedule_end_date(args, unique_posts_list, post_projects)
    
    if not end_date_val:
        frappe.throw(_("No end date specified."))
    
    # Collect all dates and posts for bulk processing
    existing_schedules = get_existing_post_schedules(args, end_date_val, unique_posts_list)
    
    # Create a set for quick lookup
    existing_schedules_set = {(s["post"], cstr(s["date"])): s["name"] for s in existing_schedules}
    
    creation = now()
    owner = frappe.session.user
    operations_role_val = ""
    shift_val = ""
    post_abbrv_val = ""
    site_val = ""
    project_detail_val = ""
    previous_post = ""
    insert_post_flag = False
    delete_post_list = []
    
    # Get week days for Weekly repeat
    week_days = get_week_days(args) if args.repeat == "Weekly" else []
    if args.repeat == "Weekly" and not week_days:
        frappe.throw(_("Please select at least one weekday for weekly repetition."))
    
    insert_query = """
        Insert Into
            `tabPost Schedule`
            (
                `name`, `post`, `operations_role`, `post_abbrv`, `shift`, `site`,
                `project`, `date`, `post_status`, `owner`, `modified_by`, `creation`, `modified`
            )
        Values
    """
    query_values = []
    
    for post_name_iter in unique_posts_list:
        if previous_post != post_name_iter:
            previous_post = post_name_iter
            post_details_val = get_post_details(post_name_iter)
            if post_details_val:
                operations_role_val = post_details_val["post_template"]
                shift_val = post_details_val["site_shift"]
                post_abbrv_val = post_details_val["post_abbrv"]
                site_val = post_details_val["site"]
                project_detail_val = post_details_val["project"]
        
        # Handle different repeat patterns
        if args.repeat in ["Does not repeat", "Selected Days Only"]:
            dates_to_process = post_wise_dates.get(post_name_iter, [])
        else:
            # Select a non-empty start date for repeating patterns
            from_date = (
                args.get("client_post_off_from_date")
                or args.get("post_off_from_date")
                or args.get("plan_from_date")
            )
            if not from_date:
                frappe.throw(_("A valid start date is required to generate repeating schedules."))
            # Use appropriate frequency based on repeat type
            if args.repeat == "Monthly":
                dates_to_process = pd.date_range(start=from_date, end=end_date_val, freq="MS")
            elif args.repeat == "Yearly":
                dates_to_process = pd.date_range(start=from_date, end=end_date_val, freq="YS")
            else:
                # Default: generate daily dates (used for Weekly and other patterns)
                dates_to_process = pd.date_range(start=from_date, end=end_date_val)
        
        for date_item in dates_to_process:
            # Filter by weekday for Weekly repeat
            if args.repeat == "Weekly" and getdate(date_item).strftime("%A") not in week_days:
                continue 
            
            date_str = cstr(date_item.date()) if hasattr(date_item, 'date') else cstr(date_item)
            
            if (post_name_iter, date_str) in existing_schedules_set:
                delete_post_list.append(existing_schedules_set[(post_name_iter, date_str)])
            
            name = f"{post_name_iter}_{date_str}"
            query_values.append(f"""
                (
                    "{name}", "{post_name_iter}", "{operations_role_val}", "{post_abbrv_val}", "{shift_val}", "{site_val}",
                    "{project_detail_val}", "{date_str}", "Client Post Off", "{owner}", "{owner}", "{creation}", "{creation}"
                )""")
            insert_post_flag = True
    
    if insert_post_flag and query_values:
        insert_query += ",\n".join(query_values)
        
        insert_query += f"""
            On Duplicate Key Update
            modified_by = Values(modified_by),
            modified = "{creation}",
            operations_role = Values(operations_role),
            post_abbrv = Values(post_abbrv),
            shift = Values(shift),
            project = Values(project),
            site = Values(site),
            post_status = "Client Post Off",
            date= Values(date)
        """
        
        if delete_post_list:
            frappe.db.delete("Post Schedule", {"name": ["in", list(set(delete_post_list))]})
        frappe.db.sql(insert_query)
        frappe.db.commit()

def plan_post(posts, args):
	""" This function sets the post status to planned provided a post, start date and an end date """

	end_date_val = args.plan_end_date if args.plan_end_date and not cint(args.project_end_date) else None
	posts_list = json.loads(posts)

	# Extract unique posts
	unique_posts_list = list(set(post["post"] for post in posts_list))

	# Post wise dates mapping
	post_wise_dates = defaultdict(list)
	for post in posts_list:
		post_wise_dates[post["post"]].append(pd.to_datetime(post["date"]))

	# Fetch all projects linked to posts
	post_projects = {
		p["name"]: p["project"] for p in frappe.get_all(
			"Operations Post",
			filters={"name": ["in", unique_posts_list]},
			fields=["name", "project"]
		)
	}

	# If project_end_date is set, get contract end dates in bulk
	if cint(args.project_end_date) and not args.plan_end_date and not cint(args.selected_days_only):
		project_names = list(post_projects.values())
		if project_names:
			contract_end_dates = frappe.get_all(
				"Contracts",
				filters={"project": ["in", project_names]},
				fields=["project", "end_date"],
				as_list=True
			)
			contract_map = dict(contract_end_dates) # Convert list of lists/tuples to dict

			for post_name_iter in unique_posts_list:
				project_val = post_projects.get(post_name_iter)
				if project_val:
					end_date_val = contract_map.get(project_val)
					if not end_date_val:
						frappe.throw(_("No end date set for contract linked to project {0}".format(project_val)))
		else: # No projects, so can"t determine end_date from project
			if not args.plan_end_date: # If no specific end date is provided either
				 frappe.throw(_("No projects found to determine project end date, and no specific end date provided."))


	if not end_date_val and not cint(args.selected_days_only):
		frappe.throw(_("No end date specified."))

	# Collect all dates and posts for bulk processing
	existing_schedules = get_existing_post_schedules_for_plan_post(args, end_date_val, posts_list)

	# Create a set for quick lookup
	existing_schedules_set = {(s["post"], cstr(s["date"])): s["name"] for s in existing_schedules}

	creation = now()
	owner = frappe.session.user
	operations_role_val = ""
	shift_val = ""
	post_abbrv_val = ""
	site_val = ""
	project_detail_val = ""
	previous_post = ""
	insert_post_flag = False
	delete_post_list = []

	insert_query = """
		Insert Into
			`tabPost Schedule`
			(
				`name`, `post`, `operations_role`, `post_abbrv`, `shift`, `site`,
				`project`, `date`, `post_status`, `owner`, `modified_by`, `creation`, `modified`
			)
		Values
	"""
	query_values_plan = []

	for post_name_iter2 in unique_posts_list:
		if previous_post != post_name_iter2:
			previous_post = post_name_iter2
			post_details_val = get_post_details(post_name_iter2)
			if post_details_val:
				operations_role_val = post_details_val["post_template"]
				shift_val = post_details_val["site_shift"]
				post_abbrv_val = post_details_val["post_abbrv"]
				site_val = post_details_val["site"]
				project_detail_val = post_details_val["project"]

		dates_to_plan = post_wise_dates.get(post_name_iter2, []) if cint(args.selected_days_only) else pd.date_range(start=args.plan_from_date, end=end_date_val)

		for date_item in dates_to_plan:
			date_str = cstr(date_item.date())
			if (post_name_iter2, date_str) in existing_schedules_set:
				delete_post_list.append(existing_schedules_set[(post_name_iter2, date_str)])

			name = f"{post_name_iter2}_{date_str}"
			query_values_plan.append(f"""
				(
					"{name}", "{post_name_iter2}", "{operations_role_val}", "{post_abbrv_val}", "{shift_val}", "{site_val}",
					"{project_detail_val}", "{date_str}", "Planned", "{owner}", "{owner}", "{creation}", "{creation}"
				)""")
			insert_post_flag = True

	if insert_post_flag and query_values_plan:
		insert_query += ",\n".join(query_values_plan)

		insert_query += f"""
			On Duplicate Key Update
			modified_by = Values(modified_by),
			modified = "{creation}",
			operations_role = Values(operations_role),
			post_abbrv = Values(post_abbrv),
			shift = Values(shift),
			project = Values(project),
			site = Values(site),
			post_status = "Planned",
			date= Values(date)
		"""

		if delete_post_list: # Check if list is not empty
			frappe.db.delete("Post Schedule", {"name": ["in", list(set(delete_post_list))]})
		frappe.db.sql(insert_query)
		frappe.db.commit()

def cancel_post(posts, args):
	end_date_val = None

	if args.cancel_end_date and not cint(args.project_end_date):
		end_date_val = args.cancel_end_date

	for post_item in json.loads(posts):
		if cint(args.project_end_date) and not args.cancel_end_date:
			project_val = frappe.db.get_value("Operations Post", post_item["post"], ["project"])
			if frappe.db.exists("Contracts", {"project": project_val}):
				contract, contract_end_date = frappe.db.get_value("Contracts", {"project": project_val}, ["name", "end_date"])
				if not contract_end_date:
					frappe.throw(_("No end date set for contract {contract}".format(contract=contract)))
				end_date_val = contract_end_date # Assign to outer scope
			else:
				frappe.throw(_("No contract linked with project {project}".format(project=project_val)))

		if not end_date_val: # Ensure end_date is set before proceeding
			frappe.throw(_("End date for cancellation not determined."))

		for date_item in pd.date_range(start=args.cancel_from_date, end=end_date_val):
			date_str = cstr(date_item.date())
			if frappe.db.exists("Post Schedule", {"date": date_str, "post": post_item["post"]}):
				delete_existing_post_schedules(date_str, post_item["post"])

			doc = frappe.new_doc("Post Schedule")
			doc.post = post_item["post"]
			doc.date = date_str
			doc.paid = args.suspend_paid
			doc.post_status = "Cancelled"
			doc.save(ignore_permissions=True)
	frappe.db.commit()

def suspend_post(posts, args):
	end_date_val = None

	if args.suspend_to_date and not cint(args.project_end_date):
		end_date_val = args.suspend_to_date

	for post_item in json.loads(posts):
		if cint(args.project_end_date) and not args.suspend_to_date:
			project_val = frappe.db.get_value("Operations Post", post_item["post"], ["project"])
			if frappe.db.exists("Contracts", {"project": project_val}):
				contract, contract_end_date = frappe.db.get_value("Contracts", {"project": project_val}, ["name", "end_date"])
				if not contract_end_date:
					frappe.throw(_("No end date set for contract {contract}".format(contract=contract)))
				end_date_val = contract_end_date
			else:
				frappe.throw(_("No contract linked with project {project}".format(project=project_val)))

		if not end_date_val: # Ensure end_date is set
				frappe.throw(_("End date for suspension not determined."))

		for date_item in pd.date_range(start=args.suspend_from_date, end=end_date_val):
			date_str = cstr(date_item.date())
			if frappe.db.exists("Post Schedule", {"date": date_str, "post": post_item["post"]}):
				delete_existing_post_schedules(date_str, post_item["post"])

			doc = frappe.new_doc("Post Schedule")
			doc.post = post_item["post"]
			doc.date = date_str
			doc.paid = args.suspend_paid

			doc.post_status = "Suspended"
			doc.save(ignore_permissions=True)
	frappe.db.commit()

def post_off(posts, args):
	if args.repeat:
		posts_list = json.loads(posts)
		# Extract unique posts
		unique_posts_list = list(set(post["post"] for post in posts_list))

		# Fetch all projects linked to posts
		post_projects = get_post_porjects(unique_posts_list)

		end_date_val = get_post_schedule_end_date(args, unique_posts_list, post_projects)
		if not end_date_val:
			frappe.throw(_("No end date specified."))

		# Collect all dates and posts for bulk processing
		existing_schedules = get_existing_post_schedules(args, end_date_val, unique_posts_list)

		# Create a set for quick lookup
		existing_schedules_set = {(s["post"], cstr(s["date"])): s["name"] for s in existing_schedules}

		insert_post_schedule(args, unique_posts_list, existing_schedules_set, end_date_val, posts_list)

def get_existing_post_schedules_for_plan_post(args, end_date, posts_list):
    # Extract unique posts
    unique_posts_list = list(set(post["post"] for post in posts_list))
    
    # Determine the from_date field based on the operation, with explicit fallback
    from_date = args.get("plan_from_date")
    if from_date in (None, ""):
        from_date = args.get("client_post_off_from_date")
    
    # Validate that a from_date value is provided
    if not from_date:
        frappe.throw(_("Either Plan From Date or Client Post Off From Date must be provided."))
    
    if cint(args.selected_days_only):
        schedules = []
        for post in posts_list:
            if frappe.db.exists("Post Schedule", {"post": post["post"], "date": post["date"]}):
                schedules.append(frappe.get_value("Post Schedule", {"post": post["post"], "date": post["date"]}, ["name", "post", "date"], as_dict=True))
        return schedules
    else:
        return frappe.get_all(
            "Post Schedule",
            filters={
                "date": ["between", [from_date, end_date]],
                "post": ["in", unique_posts_list]
            },
            fields=["name", "post", "date"]
        )

def get_post_porjects(unique_posts_list):
	if not unique_posts_list: return {}
	return {
		p["name"]: p["project"] for p in frappe.get_all(
			"Operations Post",
			filters={"name": ["in", unique_posts_list]},
			fields=["name", "project"]
		)
	}

def get_post_schedule_end_date(args, unique_posts_list, post_projects={}):
    end_date_val = args.repeat_till if args.repeat_till and not cint(args.project_end_date) else None

    from_date_for_logic = (
        args.client_post_off_from_date if "client_post_off_from_date" in args 
        else args.post_off_from_date if "post_off_from_date" in args 
        else args.plan_from_date
    )

    if args.repeat in ["Does not repeat", "Selected Days Only"]:
        end_date_val = get_last_day(from_date_for_logic)


    if cint(args.project_end_date) and post_projects and not args.repeat_till:
        project_names = list(post_projects.values())
        if project_names:
            contract_end_dates = frappe.get_all(
                "Contracts",
                filters={"project": ["in", project_names]},
                fields=["project", "end_date"],
                as_list=True
            )
            contract_map = dict(contract_end_dates)
            applicable_end_dates = [contract_map.get(proj) for proj in project_names if contract_map.get(proj)]
            if applicable_end_dates:
                end_date_val = min(applicable_end_dates)
            else:
                if not args.repeat_till:
                    frappe.throw(_("No contract end dates found for associated projects, and no specific 'Repeat Till' date provided."))
        elif not args.repeat_till:
            frappe.throw(_("No projects to determine project end date, and no specific 'Repeat Till' date provided."))

    return end_date_val

def get_existing_post_schedules(args, end_date, unique_posts_list):
    if not unique_posts_list: 
        return []
    
    # Determine the from_date for the query using safe lookups and fallback
    from_date_for_query = args.get("plan_from_date")
    if from_date_for_query in (None, ""):
        from_date_for_query = args.get("client_post_off_from_date")
    if from_date_for_query in (None, ""):
        from_date_for_query = args.get("post_off_from_date")

    # Validate that a from_date value is provided for the query
    if not from_date_for_query:
        frappe.throw(_("A valid from date (Plan From Date, Client Post Off From Date, or Post Off From Date) must be provided."))
    
    return frappe.get_all(
        "Post Schedule",
        filters={
            "date": ["between", [from_date_for_query, end_date]],
            "post": ["in", unique_posts_list]
        },
        fields=["name", "post", "date"]
    )

def insert_post_schedule(args, unique_posts_list, existing_schedules_set, end_date, posts_orig_list):
	from one_fm.api.mobile.roster import month_range
	creation = now()
	owner = frappe.session.user
	post_details_val = {"post_template": "", "site_shift": "", "site": "", "project": "", "post_abbrv": ""}
	previous_post = ""
	insert_post_flag = False
	delete_post_list = []
	week_days = get_week_days(args)
	post_date_map = {}
	if args.repeat in ["Monthly", "Yearly", "Does not repeat", "Selected Days Only"]:
		post_date_map = get_post_date_map(unique_posts_list, posts_orig_list)

	insert_query = get_insert_post_schedule_query_prefix()
	query_values_insert = []
	for post_name_iter3 in unique_posts_list:
		if previous_post != post_name_iter3:
			previous_post = post_name_iter3
			post_details_val=get_post_details(post_name_iter3)

		# Ensure post_details_val is not None before proceeding
		if not post_details_val: post_details_val = {"post_template": "", "site_shift": "", "site": "", "project": "", "post_abbrv": ""}


		if args.repeat in ["Monthly", "Yearly", "Does not repeat", "Selected Days Only"]:
			for post_date_iter in post_date_map.get(post_name_iter3, []):
				if args.repeat == "Monthly":
					for date_item in month_range(post_date_iter, end_date):
						date_str = cstr(date_item.date())
						delete_post_list = get_delete_posts(post_name_iter3, date_str, existing_schedules_set, delete_post_list)
						query_values_insert.append(get_insert_post_schedule_query(post_name_iter3, date_str, post_details_val, args, owner, creation))
						insert_post_flag = True
				elif args.repeat == "Yearly":
					for date_item in pd.date_range(start=post_date_iter, end=end_date, freq=pd.DateOffset(years=1)):
						date_str = cstr(date_item.date())
						delete_post_list = get_delete_posts(post_name_iter3, date_str, existing_schedules_set, delete_post_list)
						query_values_insert.append(get_insert_post_schedule_query(post_name_iter3, date_str, post_details_val, args, owner, creation))
						insert_post_flag = True
				elif args.repeat in ["Does not repeat", "Selected Days Only"]:
					delete_post_list = get_delete_posts(post_name_iter3, post_date_iter, existing_schedules_set, delete_post_list)
					query_values_insert.append(get_insert_post_schedule_query(post_name_iter3, post_date_iter, post_details_val, args, owner, creation))
					insert_post_flag = True

		if args.repeat in ["Daily", "Weekly"]:
			# Use post_off_from_date from args for this specific logic path
			start_date_for_loop = args.post_off_from_date if "post_off_from_date" in args else args.plan_from_date # Fallback if not present
			for date_item in pd.date_range(start=start_date_for_loop, end=end_date):
				if args.repeat == "Weekly" and getdate(date_item).strftime("%A") not in week_days:
					continue
				date_str = cstr(date_item.date())
				delete_post_list = get_delete_posts(post_name_iter3, date_str, existing_schedules_set, delete_post_list)
				query_values_insert.append(get_insert_post_schedule_query(post_name_iter3, date_str, post_details_val, args, owner, creation))
				insert_post_flag = True

	if insert_post_flag and query_values_insert:
		insert_query += ",\n".join(query_values_insert)
		insert_query = get_insert_post_schedule_query_tail_end(insert_query, creation)
		if delete_post_list:
			frappe.db.delete("Post Schedule", {"name": ["in", list(set(delete_post_list))]})
		frappe.db.sql(insert_query)
		frappe.db.commit()

def get_week_days(args):
	week_days = []
	if args.repeat == "Weekly":
		if args.sunday: week_days.append("Sunday")
		if args.monday: week_days.append("Monday")
		if args.tuesday: week_days.append("Tuesday")
		if args.wednesday: week_days.append("Wednesday")
		if args.thursday: week_days.append("Thursday")
		if args.friday: week_days.append("Friday")
		if args.saturday: week_days.append("Saturday")
	return week_days

def get_post_date_map(unique_posts_list, posts_orig_list):
	post_date_map = {}
	for post_name_iter4 in unique_posts_list:
		post_date_map[post_name_iter4] = [p["date"] for p in posts_orig_list if p["post"] == post_name_iter4]
	return post_date_map

def get_insert_post_schedule_query_prefix():
	return """
		Insert Into
			`tabPost Schedule`
			(
				`name`, `post`, `operations_role`, `post_abbrv`, `shift`, `site`,
				`project`, `paid`, `date`, `post_status`, `owner`, `modified_by`, `creation`, `modified`
			)
		Values
	"""

def get_post_details(post_name_arg):
	post_details_val = frappe.db.get_value(
		"Operations Post",
		post_name_arg,
		["post_template", "site_shift", "site", "project"],
		as_dict=True
	)
	if post_details_val:
		if post_details_val.get("post_template"):
			post_details_val["post_abbrv"] = frappe.db.get_value("Operations Role", post_details_val["post_template"], ["post_abbrv"])
		else:
			post_details_val["post_abbrv"] = ""
		return post_details_val
	return {"post_template": "", "site_shift": "", "site": "", "project": "", "post_abbrv": ""}


def get_delete_posts(post_name_arg, date_str, existing_schedules_set, delete_post_list_arg=None):
	if delete_post_list_arg is None:
		delete_post_list_arg = []
	if (post_name_arg, date_str) in existing_schedules_set:
		delete_post_list_arg.append(existing_schedules_set[(post_name_arg, date_str)])
	return delete_post_list_arg


def get_insert_post_schedule_query(post_name_arg, date_str, post_details_arg, args, owner, creation):
	name = f"{post_name_arg}_{date_str}"
	pt = post_details_arg.get("post_template", "") if post_details_arg else ""
	pa = post_details_arg.get("post_abbrv", "") if post_details_arg else ""
	ss = post_details_arg.get("site_shift", "") if post_details_arg else ""
	s = post_details_arg.get("site", "") if post_details_arg else ""
	p = post_details_arg.get("project", "") if post_details_arg else ""

	return f"""(
			"{name}", "{post_name_arg}", "{pt}", "{pa}",
			"{ss}", "{s}", "{p}",
			"{args.post_off_paid}", "{date_str}", "Post Off", "{owner}", "{owner}", "{creation}", "{creation}"
		)"""


def get_insert_post_schedule_query_tail_end(insert_query_arg, creation):
	insert_query_arg += f"""
		On Duplicate Key Update
		modified_by = Values(modified_by),
		modified = "{creation}",
		operations_role = Values(operations_role),
		post_abbrv = Values(post_abbrv),
		shift = Values(shift),
		project = Values(project),
		site = Values(site),
		post_status = "Post Off",
		date= Values(date)
	"""
	return insert_query_arg

def delete_existing_post_schedules(date_str_arg,post_name_arg):
	try:
		frappe.db.sql(f"""DELETE from `tabPost Schedule` where date = "{date_str_arg}" and post = "{post_name_arg}" """)
		frappe.db.commit()
	except:
		frappe.log_error(message=frappe.get_traceback(), title="Error Deleting Post Schedules")

@frappe.whitelist()
def dayoff(employees, client_day_off=0, selected_dates=0, selected_reliever=None, repeat=0, repeat_freq=None, week_days=[], repeat_till=None, project_end_date=None):
	try:
		check_employee_roster_permission(json.loads(employees))
		run_roster_action("Day Off", {
			"employees": employees, "client_day_off": client_day_off, "selected_dates": selected_dates,
			"selected_reliever": selected_reliever, "repeat": repeat, "repeat_freq": repeat_freq,
			"week_days": week_days, "repeat_till": repeat_till, "project_end_date": project_end_date,
		})
		update_roster(key="roster_view")
		return response("success", 200, {"message":"Days Off set successfully."})
	except Exception as e:
		# HTTP 200 so the JS callback fires and error_handler(res) shows the message.
		frappe.db.rollback()
		if not isinstance(e, frappe.ValidationError):
			frappe.log_error(message=frappe.get_traceback(), title="Day Off Error")
		return response("error", 200, None, str(e))


ROSTER_EDIT_ROLES = ("Operations Manager", "Site Supervisor", "Shift Manager", "Shift Supervisor", "Projects Manager", "System Manager")


AL_RELIEF_SCRIPT = "Roster - Assign Annual Leave Reliever"


class AnnualLeaveReliefOvertimeError(frappe.ValidationError):
	"""The reliever has Over-Time schedules in the relief range and cancel_overtime was not set."""


def check_al_relief_permission(employee):
	"""Only roster editors with roster permission on the employee may assign an annual leave reliever."""
	if not set(ROSTER_EDIT_ROLES) & set(frappe.get_roles()):
		frappe.throw(_("You are not permitted to assign an annual leave reliever."), frappe.PermissionError)
	check_employee_roster_permission([{"employee": employee}])


@frappe.whitelist()
def get_al_relief_context(employee: str, from_date: str, to_date: str, leave_application: str | None = None) -> dict:
	"""Covered employee, leave and post shown in the Assign Annual Leave Reliever dialog."""
	from one_fm.one_fm.processa_rules import site_rules

	check_al_relief_permission(employee)
	rules = site_rules(AL_RELIEF_SCRIPT)
	if not rules:
		frappe.throw(_("Server Script {0} is missing. Import the Employee Schedule Generator process.").format(AL_RELIEF_SCRIPT))
	leave, post = rules["check_al_relief"](employee, from_date, to_date, leave_application)
	return {
		"employee": employee,
		"employee_name": post.employee_name,
		"leave_application": leave.name,
		"leave_type": leave.leave_type,
		"from_date": cstr(getdate(from_date)),
		"to_date": cstr(getdate(to_date)),
		"project": post.project,
		"site": post.site,
		"shift": post.shift,
		"operations_role": post.custom_operations_role_allocation,
	}


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_al_relievers_query(doctype, txt, searchfield, start, page_len, filters):
	"""Reliever options for the Assign Annual Leave Reliever dialog as (name, employee_name, tag).

	filters: employee (the covered employee), from_date, to_date. Lists active shift-working
	employees not on Open/Approved leave and not already relieving in the range; the tag warns
	when the reliever's Basic schedule in the range will be overridden.
	"""
	if not set(ROSTER_EDIT_ROLES) & set(frappe.get_roles()):
		frappe.throw(_("You are not permitted to assign an annual leave reliever."), frappe.PermissionError)

	filters = filters or {}
	from_date, to_date = getdate(filters.get("from_date")), getdate(filters.get("to_date"))

	Employee = frappe.qb.DocType("Employee")
	LeaveApplication = frappe.qb.DocType("Leave Application")
	EmployeeSchedule = frappe.qb.DocType("Employee Schedule")

	# isnotnull: a NULL in a NOT IN subquery would exclude every employee.
	on_leave = (
		frappe.qb.from_(LeaveApplication)
		.select(LeaveApplication.employee)
		.where(LeaveApplication.employee.isnotnull())
		.where(LeaveApplication.status.isin(["Open", "Approved"]))
		.where(LeaveApplication.docstatus < 2)
		.where(LeaveApplication.from_date <= to_date)
		.where(LeaveApplication.to_date >= from_date)
	)
	relieving = (
		frappe.qb.from_(EmployeeSchedule)
		.select(EmployeeSchedule.employee)
		.where(EmployeeSchedule.employee.isnotnull())
		.where(EmployeeSchedule.date[from_date:to_date])
		.where((EmployeeSchedule.is_annual_leave_reliever == 1) | (EmployeeSchedule.is_relieving_schedule == 1))
	)
	query = (
		frappe.qb.from_(Employee)
		.select(Employee.name, Employee.employee_name)
		.where(Employee.status == "Active")
		.where(Employee.shift_working == 1)
		.where(Employee.attendance_by_timesheet == 0)
		.where(Employee.name != cstr(filters.get("employee")))
		.where(Employee.name.notin(on_leave))
		.where(Employee.name.notin(relieving))
		.orderby(Employee.name)
		.limit(page_len)
		.offset(start)
	)
	if txt:
		query = query.where(Employee.name.like(f"%{txt}%") | Employee.employee_name.like(f"%{txt}%"))

	rows = query.run(as_dict=True)
	if not rows:
		return []

	scheduled = set(
		frappe.qb.from_(EmployeeSchedule)
		.select(EmployeeSchedule.employee)
		.distinct()
		.where(EmployeeSchedule.employee.isin([row.name for row in rows]))
		.where(EmployeeSchedule.roster_type == "Basic")
		.where(EmployeeSchedule.date[from_date:to_date])
		.run(pluck=True)
	)
	override_tag = _("Schedule will be overridden")
	return [(row.name, row.employee_name, override_tag if row.name in scheduled else "") for row in rows]


@frappe.whitelist(methods=["POST"])
def assign_annual_leave_reliever(employee: str, leave_application: str, from_date: str, to_date: str, reliever: str, cancel_overtime: int = 0) -> dict:
	"""Roster `reliever` on the on-leave `employee`'s post for every day from from_date to to_date.

	Over-Time contract: if the reliever has Over-Time in the range and cancel_overtime is 0,
	nothing is written and AnnualLeaveReliefOvertimeError is raised. Call again with
	cancel_overtime=1 to delete it and proceed.

	Returns {"schedules": [names], "deleted_overtime": [names]}.
	"""
	check_al_relief_permission(employee)
	# Any exception rolls the whole request back, the instance included.
	result = run_roster_action("Annual Leave Relief", {
		"employee": employee, "leave_application": leave_application, "from_date": from_date,
		"to_date": to_date, "reliever": reliever, "cancel_overtime": cancel_overtime,
	})
	if result.get("overtime_conflict"):
		frappe.throw(result.overtime_conflict, exc=AnnualLeaveReliefOvertimeError, title=_("Reliever Has Overtime"))
	return result.get("al_relief")


@frappe.whitelist()
def assign_staff(employees, shift, custom_is_reliever, custom_is_weekend_reliever, custom_operations_role_allocation=None, request_employee_assignment=None):
	if not employees:
		frappe.throw("Please select employees first")

	shift_name_val, site_val, project_val = frappe.db.get_value("Operations Shift", shift, ["name", "site", "project"])
	check_site_roster_permission(site_val)

	try:
		employees_list_json = json.loads(employees)
		# For large batches, offload each assignment to a background worker so the
		# web request returns quickly; for small batches, run inline (avoids queue overhead).
		use_async = len(employees_list_json) > 10
		for employee_name_iter in employees_list_json:
			if not cint(request_employee_assignment):
				if use_async:
					frappe.enqueue(
						assign_job,
						employee=employee_name_iter,
						shift=shift_name_val,
						site=site_val, project=project_val,
						custom_operations_role_allocation=custom_operations_role_allocation,
						custom_is_reliever=custom_is_reliever,
						custom_is_weekend_reliever=custom_is_weekend_reliever,
						is_async=True, queue="long"
					)
				else:
					assign_job(
						employee=employee_name_iter,
						shift=shift_name_val,
						site=site_val, project=project_val,
						custom_operations_role_allocation=custom_operations_role_allocation,
						custom_is_reliever=custom_is_reliever,
						custom_is_weekend_reliever=custom_is_weekend_reliever
					)
			else:
				emp_project_db, emp_site_db, emp_shift_db = frappe.db.get_value("Employee", employee_name_iter, ["project", "site", "shift"])

				if emp_project_db != project_val or emp_site_db != site_val or emp_shift_db != shift_name_val:
					frappe.enqueue(create_request_employee_assignment, employee=employee_name_iter,
								   from_shift=emp_shift_db, to_shift=shift_name_val, is_async=True, queue="long")

		frappe.enqueue(update_roster, key="staff_view", is_async=True, queue="long")
		return response("Success", 200, {"message": "Assignment request processed."})

	except Exception as e:
		frappe.log_error(message=frappe.get_traceback(), title="Assign Staff Error")
		return response("Error", 500, None, str(e))


def create_request_employee_assignment(employee, from_shift, to_shift):
	req_ea_doc = frappe.new_doc("Request Employee Assignment")
	req_ea_doc.employee = employee
	req_ea_doc.from_shift = from_shift
	req_ea_doc.to_shift = to_shift
	req_ea_doc.save(ignore_permissions=True)
	frappe.db.commit()


def assign_job(employee, shift, site, project, custom_operations_role_allocation, custom_is_reliever, custom_is_weekend_reliever):
	update_values = {
		"shift": shift,
		"site": site,
		"project": project,
		"custom_operations_role_allocation": custom_operations_role_allocation,
		"custom_is_reliever": custom_is_reliever,
		"custom_is_weekend_reliever": custom_is_weekend_reliever
	}
	frappe.db.set_value("Employee", employee, update_values)
	frappe.db.commit()


@frappe.whitelist(allow_guest=True)
def search_staff(key, search_term):
	conds = ""
	# Use query parameters to prevent SQL injection vulnerabilities
	sql_params = {}

	if key == "customer" and search_term:
		conds += "AND prj.customer LIKE %(customer)s AND emp.project=prj.name"
		sql_params["customer"] = f"%{search_term}%"
	elif key == "employee_id" and search_term:
		conds += "AND emp.employee_id LIKE %(employee_id)s "
		sql_params["employee_id"] = f"%{search_term}%"
	elif key == "project" and search_term:
		conds += "AND emp.project LIKE %(project)s "
		sql_params["project"] = f"%{search_term}%"
	elif key == "site" and search_term:
		conds += "AND emp.site LIKE %(site)s "
		sql_params["site"] = f"%{search_term}%"
	elif key == "employee_name" and search_term:
		conds += "AND emp.employee_name LIKE %(name)s "
		sql_params["name"] = f"%{search_term}%"
	else:
		return []


	data = frappe.db.sql(f"""
		SELECT
			DISTINCT emp.name, emp.employee_id, emp.employee_name, emp.image,
			emp.one_fm_nationality as nationality, usr.mobile_no, usr.name as email,
			emp.designation, emp.department, emp.shift, emp.site, emp.project
		FROM `tabEmployee` AS emp
		JOIN `tabUser` AS usr ON emp.user_id = usr.name
		LEFT JOIN `tabProject` AS prj ON emp.project = prj.name
		WHERE 1=1
		{conds}
	""", values=sql_params, as_dict=1)
	return data

@frappe.whitelist()
def get_employee_detail(employee_pk):
	if employee_pk:
		employee_data = frappe.db.get_value("Employee", employee_pk,
											["name", "employee_id", "employee_name", "enrolled", "cell_number"],
											as_dict=1)
		if employee_data:
			return employee_data
	return None


def create_employee_schedule():
    """
    Generate employee schedules for the month after the next.
    """
    today_date = getdate(nowdate())
    target_month_start = get_first_day(add_months(today_date, 1))
    target_month_end = get_last_day(add_months(today_date, 1))
    weeks = split_into_weeks_with_sunday_as_first_day(target_month_start, target_month_end)

    shifts_with_auto_roster = frappe.get_all(
        "Operations Shift",
        filters={"automate_roster": 1},
        fields=["name"]
    )
    shift_names = [shift["name"] for shift in shifts_with_auto_roster]

    if not shift_names:
        return

    employees = frappe.get_all(
        "Employee",
        filters={
            "shift": ["in", shift_names],
            "status": "Active"
        },
        fields=[
            "name", "employee_name", "department", "day_off_category", "number_of_days_off",
            "custom_operations_role_allocation", "shift", "date_of_joining", "relieving_date"
        ]
    )

    leave_dates_by_employee = get_leave_dates_by_employee_during_date_range(target_month_start, target_month_end)

    for emp in employees:
        if not emp.shift or not emp.custom_operations_role_allocation:
            frappe.log_error(
                message=f"Missing shift or operations role for employee {emp.name}",
                title="Employee Schedule Creation Error"
            )
            continue

        try:
            shift_doc = frappe.get_doc("Operations Shift", emp.shift, ignore_permissions=True)
            role_doc = frappe.get_doc("Operations Role", emp.custom_operations_role_allocation, ignore_permissions=True)
        except frappe.DoesNotExistError:
            frappe.log_error(
                message=f"Invalid shift or operations role for employee {emp.name}",
                title="Employee Schedule Creation Error"
            )
            continue

        leave_dates = set(map(getdate, leave_dates_by_employee.get(emp.name, [])))
        day_off_category = emp.day_off_category
        num_days_off = emp.number_of_days_off or 0

        if day_off_category == "Weekly":
            for week in weeks:
                process_schedule_range(emp, week["start"], week["end"], leave_dates, num_days_off, day_off_category, shift_doc, role_doc)

        elif day_off_category == "Monthly":
            process_schedule_range(emp, target_month_start, target_month_end, leave_dates, num_days_off, day_off_category, shift_doc, role_doc)

    frappe.db.commit()


def process_schedule_range(emp, range_start, range_end, leave_dates, num_days_off, day_off_category, shift_doc, role_doc):
    start_date = max(range_start, emp.date_of_joining or date.min)
    end_date = min(range_end, emp.relieving_date or date.max)

    total_days_in_range = date_diff(get_last_day(end_date), get_first_day(start_date)) + 1 if day_off_category == "Monthly" else 7 # total days in month/week
    active_days = date_diff(end_date, start_date) + 1 # active days within the company considering joining/relieving date
    leave_in_range = {d for d in leave_dates if start_date <= d <= end_date}

    actual_working_days = active_days - len(leave_in_range)
	
    if actual_working_days <= 0:
        return
	
    calculated_no_of_days_off = round(actual_working_days / total_days_in_range * num_days_off)

    for day_offset in range(active_days):
        current_date = add_days(start_date, day_offset)
        if current_date in leave_in_range:
            continue

        availability = determine_availability(
            current_date,
            start_date,
            active_days,
            day_off_category,
            calculated_no_of_days_off
        )

        create_or_update_schedule_for_employee(emp, current_date, availability, shift_doc, role_doc)


def create_or_update_schedule_for_employee(employee, date_val, availability, operations_shift_doc, operations_role_doc):
	"""
	Create or update an Employee Schedule record for the given employee and date.
	"""
	try:
		date_str = cstr(date_val)
		name = f"{date_str}_{employee.name}_Basic"

		existing_schedule_name = frappe.get_value(
			"Employee Schedule",
			{"employee": employee.name, "date": date_str, "roster_type": "Basic", "shift_type": operations_shift_doc.shift_type},
			"name"
		)

		creation_ts = now()
		owner_user = frappe.session.user

		# Ensure start_time and end_time are valid time strings
		start_time_str = str(operations_shift_doc.start_time)
		end_time_str = str(operations_shift_doc.end_time)

		start_datetime = datetime.strptime(f"{date_str} {start_time_str}", "%Y-%m-%d %H:%M:%S")
		# Handle overnight shifts for end_datetime
		end_datetime_date_part = date_val
		if operations_shift_doc.start_time > operations_shift_doc.end_time: # Overnight shift
			end_datetime_date_part = add_days(date_val, 1)
		end_datetime = datetime.strptime(f"{cstr(end_datetime_date_part)} {end_time_str}", "%Y-%m-%d %H:%M:%S")

		day_off_ot = 1 if availability == "Day Off OT" else 0

		schedule_values = {
			"employee_availability": availability if availability != "Day Off OT" else "Working", # "Working" if Day Off OT
			"date": date_str,
			"shift": operations_shift_doc.name,
			"site": operations_shift_doc.site,
			"project": operations_shift_doc.project,
			"shift_type": operations_shift_doc.shift_type,
			"operations_role": operations_role_doc.name,
			"post_abbrv": operations_role_doc.post_abbrv,
			"roster_type": "Basic",
			"day_off_ot": day_off_ot,
			"start_datetime": start_datetime,
			"end_datetime": end_datetime,
			"owner": owner_user,
			"modified_by": owner_user,
			"creation": creation_ts,
			"modified": creation_ts
		}

		if existing_schedule_name:
			frappe.db.set_value("Employee Schedule", existing_schedule_name, schedule_values)
		else:
			# Create a new record
			new_schedule_doc = frappe.new_doc("Employee Schedule")
			new_schedule_doc.name = name
			new_schedule_doc.employee = employee.name
			new_schedule_doc.employee_name = employee.employee_name
			new_schedule_doc.department = employee.department
			new_schedule_doc.update(schedule_values)
			new_schedule_doc.insert(ignore_permissions=True)

	except Exception as e:
		frappe.log_error(message=f"Error for employee {employee.name} on {date_str}: {str(e)} \nTraceback: {frappe.get_traceback()}", title="Employee Schedule Error")

def get_leave_dates_by_employee_during_date_range(start_date, end_date):
    leave_applications = frappe.db.sql("""
        SELECT employee, from_date, to_date
        FROM `tabLeave Application`
        WHERE leave_type IN ('Annual Leave', 'Leave Without Pay')
		AND status = 'Approved'
        AND (
            (from_date <= %(end_date)s)
            AND
            (to_date >= %(start_date)s)
        )
    """, { "start_date": start_date, "end_date": end_date }, as_dict=True)

    leave_dates_by_employee = {}

    for row in leave_applications:
        employee = row.employee
        from_date = getdate(row.from_date)
        to_date = getdate(row.to_date)
        
        days_count = date_diff(to_date, from_date) + 1  # inclusive
        leave_days = [(add_days(from_date, i)) for i in range(days_count)]

        if employee not in leave_dates_by_employee:
            leave_dates_by_employee[employee] = set()

        leave_dates_by_employee[employee].update(leave_days)

    return leave_dates_by_employee

def determine_availability(current_date, start_date, total_days, day_off_category, num_days_off):
    """
    Determine the availability of an employee based on day-off category and number of days off.
    """
    if day_off_category == "Weekly":
        # Weekly schedule logic
        day_of_week = current_date.weekday()
        week_day_index = (day_of_week + 1) % 7  # Sunday = 0
        return "Working" if week_day_index < (7 - num_days_off) else "Day Off OT"

    elif day_off_category == "Monthly":
        # Monthly schedule logic
        day_index = date_diff(current_date, start_date)
        return "Working" if day_index < total_days - num_days_off else "Day Off OT"

    return "Working"  # Default to working if no category matches

def split_into_weeks_with_sunday_as_first_day(start_date, end_date):
    """
    Splits a given date range into weeks, with each week starting on Sunday.

    Args:
        start_date (str or datetime.date): The starting date of the range.
        end_date (str or datetime.date): The ending date of the range.

    Returns:
        list[dict]: A list of dictionaries, each containing:
            - "start" (datetime.date): Start date of the week (clipped to `start_date` if necessary).
            - "end" (datetime.date): End date of the week (clipped to `end_date` if necessary).
    """
    start = getdate(start_date)
    end = getdate(end_date)

    weekday = start.weekday()  # Monday=0 ... Sunday=6
    days_to_sunday = (weekday + 1) % 7
    start_sunday = add_days(start, -days_to_sunday)

    week_ranges = []

    current = start_sunday
    while current <= end:
        week_start = current
        week_end = add_days(week_start, 6)

        actual_start = max(week_start, start)
        actual_end = min(week_end, end)

        week_ranges.append({
            "start": getdate(actual_start),
            "end": getdate(actual_end)
        })

        current = add_days(week_end, 1)

    return week_ranges


@frappe.whitelist()
def get_employee_details(employee_id):
	try:
		employee = frappe.get_doc("Employee", employee_id)
		return {
			"project": employee.project,
			"site": employee.site,
			"shift": employee.shift,
			"custom_is_reliever": employee.custom_is_reliever,
			"custom_is_weekend_reliever": employee.custom_is_weekend_reliever,
			"custom_operations_role_allocation": employee.custom_operations_role_allocation
		}
	except frappe.DoesNotExistError:
		return {"error": f"Employee {employee_id} not found."}
	except Exception as e:
		frappe.log_error(message=frappe.get_traceback(), title=f"Error fetching details for Employee {employee_id}")
		return {"error": str(e)}


@frappe.whitelist()
def bulk_employee_record_update(updates):
	"""
	Bulk update Employee records in Frappe.

	Args:
		updates (list | str): A list of dictionaries (or JSON string representation)
							  containing employee update data. Each dictionary must
							  include "name" (Employee ID/Name) and other fields to update.

	Returns:
		dict: Success message with number of records updated, and list of failures if any.
	"""
	if isinstance(updates, str): # Handle if updates is a JSON string
		try:
			updates = json.loads(updates)
		except json.JSONDecodeError:
			frappe.throw("Invalid JSON string format for updates.")

	if not isinstance(updates, list):
		frappe.throw("Invalid data format. Expected a list of updates.")

	check_employee_roster_permission(updates, key="name")

	updated_records_names = []
	failed_updates = []

	for update_data in updates:
		employee_name_to_update = update_data.pop("name", None)
		if not employee_name_to_update:
			failed_updates.append({"reason": "Missing 'name' (Employee ID/Name) in update data.", "data": update_data})
			continue

		if not update_data: # Skip if no fields to update after popping name
			failed_updates.append({"employee": employee_name_to_update, "reason": "No fields provided for update."})
			continue


		try:
			frappe.db.set_value("Employee", employee_name_to_update, update_data)
			updated_records_names.append(employee_name_to_update)
		except Exception as e:
			frappe.log_error(message=f"Failed to update Employee {employee_name_to_update}: {str(e)} \nTraceback: {frappe.get_traceback()}", title="Bulk Employee Update Error")
			failed_updates.append({"employee": employee_name_to_update, "reason": str(e)})

	if updated_records_names: # Only commit if successful updates occurred
		frappe.db.commit()

	return {
		"message": f"Successfully updated {len(updated_records_names)} employee(s). Failures: {len(failed_updates)}.",
		"updated_employees": updated_records_names,
		"failed_updates": failed_updates
	}


@frappe.whitelist()
def get_all_projects():
    return frappe.get_list(
        "Project",
        filters={"custom_exclude_from_default_shift_checker": ["!=", 1]},
        fields=["name"],
        limit_page_length=1000
    )

@frappe.whitelist()
def suspend_employee_action(employees, selected_dates=0, repeat=0, repeat_freq=None, repeat_till=None, project_end_date=0, week_days=None):
	try:
		check_employee_roster_permission(json.loads(employees))
		run_roster_action("Suspend", {
			"employees": employees, "selected_dates": selected_dates, "repeat": repeat, "repeat_freq": repeat_freq,
			"repeat_till": repeat_till, "project_end_date": project_end_date, "week_days": week_days,
		})
		response("Success", 200, {"message": "Suspension logic scheduled successfully."})
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(message=frappe.get_traceback(), title="Suspend Employee Error")
		response("Error", 200, None, str(e))

@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_relievers_query(doctype, txt, searchfield, start, page_len, filters):
	import json
	
	Employee = frappe.qb.DocType("Employee")
	
	query = (
		frappe.qb.from_(Employee)
		.select(Employee.name, Employee.employee_name, Employee.custom_is_weekend_reliever, Employee.custom_is_reliever)
		.where(
			(Employee.status == "Active") & 
			((Employee.custom_is_reliever == 1) | (Employee.custom_is_weekend_reliever == 1))
		)
	)
	
	if txt:
		query = query.where(
			(Employee.name.like(f"%{txt}%")) | (Employee.employee_name.like(f"%{txt}%"))
		)
		
	if filters and filters.get("excluded_employees"):
		excluded = filters.get("excluded_employees")
		if isinstance(excluded, str):
			excluded = json.loads(excluded)
		if excluded:
			query = query.where(Employee.name.notin(excluded))
			
	results = query.run(as_dict=True)
	
	final_results = []
	for res in results:
		is_weekend = cint(res.get("custom_is_weekend_reliever"))
		is_reliever = cint(res.get("custom_is_reliever"))
		if is_weekend and not is_reliever:
			tag = "Weekend Reliever"
		else:
			tag = "Day Off Reliever"
		final_results.append((res.name, res.employee_name, tag))
		
	return final_results