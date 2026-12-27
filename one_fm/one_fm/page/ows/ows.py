import frappe
from bs4 import BeautifulSoup
from frappe.utils import cint, cstr, get_date_str, getdate, today, month_diff, add_months

@frappe.whitelist()
def get_profile():
    return frappe.get_doc("User", frappe.session.user)


TODO_FILTER_FIELDS = ("name", "date", "reference_type", "priority", "assigned_by", "allocated_to")


def get_todo_filters(values):
    """Turn the filters chosen on the page into list filters."""
    filters = []
    for field in TODO_FILTER_FIELDS:
        value = values.get(field)
        if not value:
            continue
        if field == "name":
            filters.append([field, "like", f"%{value}%"])
        else:
            filters.append([field, "=", get_date_str(value) if field == "date" else cstr(value)])
    return filters


@frappe.whitelist()
def get_defaults(args: str | list | None = None, has_todo_filter: str | int = 0, has_assigned_filter: str | int = 0):
    todo_values, assigned_values = frappe.parse_json(args) if args else ({}, {})
    todo_filters = get_todo_filters(todo_values) if cint(has_todo_filter) else []
    assigned_filters = get_todo_filters(assigned_values) if cint(has_assigned_filter) else []

    user = frappe.session.user
    mine = [["allocated_to", "=", user], ["status", "=", "Open"]]
    assigned = [["assigned_by", "=", user], ["status", "=", "Open"], ["allocated_to", "!=", user]]
    ToDo = frappe.qb.DocType("ToDo")

    data = frappe._dict({})
    data.reset_filters  = 0

    data.all_todos = (
        frappe.qb.from_(ToDo).select("*")
        .where((ToDo.allocated_to == user) | ((ToDo.assigned_by == user) & (ToDo.status == "Open")))
    ).run(as_dict=True)
    data.my_todo_filters = frappe.get_all("ToDo", filters=mine, fields=["reference_type", "priority", "assigned_by"], distinct=True, order_by="")
    data.assigned_todo_filters = frappe.get_all("ToDo", filters=assigned, fields=["reference_type", "priority", "allocated_to"], distinct=True, order_by="")
    data.my_todos = frappe.get_all("ToDo", filters=mine + todo_filters, fields=["*"], order_by="date asc")
    data.assigned_todos = frappe.get_all("ToDo", filters=assigned + assigned_filters, fields=["*"], order_by="date asc")

    data.scrum_projects = get_to_do_linked_projects("SCRUM")
    data.personal_projects = get_to_do_linked_projects("Personal")
    data.active_repetitive_projects = get_to_do_linked_projects("Active Repetitive")

    data.routine_tasks = get_to_do_linked_routine_task()

    data.company_objective = get_company_objective()
    data.company_objective_quarter = get_company_objective('Quarterly')
    data.my_objective = get_my_objective()
    data.company_goal = get_company_goal()

    for each in data.my_todos:
        each.description= BeautifulSoup(each.description, "lxml").text
    for one in data.assigned_todos:
        one.description= BeautifulSoup(one.description, "lxml").text
    data.filter_references = get_reference_and_users()
    if not todo_filters and not assigned_filters:
        data.reset_filters = 1

    data.okr_year = get_fiscal_year()
    return data

@frappe.whitelist()
def get_okr_details(okr_year: str | None = None, okr_quarter: str | None = None):
	data = frappe._dict({})
	data.company_objective = get_company_objective(okr_year=okr_year)
	data.company_objective_quarter = get_company_objective('Quarterly', okr_year, okr_quarter)
	data.my_objective = get_my_objective(okr_year, okr_quarter)
	data.company_goal = get_company_goal()
	return data

def get_fiscal_year():
	query = '''
		select
			name as id, name as text
		from
			`tabFiscal Year`
		where
			disabled != 1
	'''
	return frappe.db.sql(query, as_dict=True)

def get_objectives(filters, year=None, quarter=None):
	"""Return the objectives of a year and quarter, or those running today when no year is given."""
	if year:
		filters["year"] = cstr(year)
		if quarter:
			filters["quarter"] = cstr(quarter)
	else:
		filters.update({"start_date": ["<=", today()], "end_date": [">=", today()]})
	return frappe.get_all("Objective Key Result", filters=filters, fields=[
		"name", "okr_title", "employee", "description", "year", "quarter", "okr_for", "start_date", "end_date"
	])


def get_company_objective(okr_for='Yearly', okr_year=False, okr_quarter=False):
	results = get_objectives({"company_objective": 1, "okr_for": okr_for}, okr_year, okr_quarter)
	if results:
		if okr_year or okr_for == 'Yearly':
			return results[0]
		elif okr_for == 'Quarterly':
			quarter = get_the_quarter(results[0].start_date, results[0].end_date)
			if quarter:
				for result in results:
					if result.quarter == quarter:
						return result

	return False

def get_the_quarter(start_date, end_date, date=today()):
	months_in_qtr = month_diff(end_date, start_date)/4
	if getdate(start_date) <= getdate(date) <= add_months(start_date, months_in_qtr-1):
		return "Q1"
	if add_months(start_date, months_in_qtr) <= getdate(date) <= add_months(start_date, (2*months_in_qtr)-1):
		return "Q2"
	if add_months(start_date, (2*months_in_qtr)) <= getdate(date) <= add_months(start_date, (3*months_in_qtr)-1):
		return "Q3"
	if add_months(start_date, (3*months_in_qtr)) <= getdate(date) <= add_months(start_date, (4*months_in_qtr)-1):
		return "Q4"
	return False

def get_company_goal():
	query = '''
		select
			name, okr_title, employee, description, year, quarter, okr_for, start_date, end_date
		from
			`tabObjective Key Result`
		where
			is_company_goal = 1
	'''
	result = frappe.db.sql(query, as_dict=True)
	if result:
		return result[0].name
	return ""

def get_my_objective(year=False, quarter=False):
	employee = frappe.db.get_value('Employee', {'user_id': frappe.session.user})
	if employee:
		results = get_objectives({"employee": employee, "okr_for": "Quarterly"}, year, quarter)
		if results and year:
			return results[0]
		if results:
			quarter = get_the_quarter(results[0].start_date, results[0].end_date)
			if quarter:
				for result in results:
					if result.quarter == quarter:
						return result

		return False

def get_to_do_linked_routine_task():
	query = '''
		select
			ta.name as task, t.name as todo
		from
			`tabTask` ta, `tabToDo` t
		where
			t.reference_type = "Task" and t.reference_name = ta.name and ta.is_routine_task = 1
			and t.allocated_to = %s
	'''

	return frappe.db.sql(query, (frappe.session.user,), as_dict=True)

def get_to_do_linked_projects(type):
    query = '''
        select
            p.name as project, t.name as todo
        from
            `tabProject` p, `tabToDo` t
        where
            t.reference_type = "Project" and t.reference_name = p.name and p.type = %s
            and t.allocated_to = %s
    '''

    return frappe.db.sql(query, (type, frappe.session.user), as_dict=True)

def get_reference_and_users():
    """
    Get the a list of doctypes for reference and users for assignment
    """

    doctypes = frappe.db.sql("select name as id,name as text from `tabDocType` where istable = '0'",as_dict=1)
    users=frappe.db.sql("select name as id,name as text from `tabUser` where enabled = '1'",as_dict=1)
    return [doctypes,users]
