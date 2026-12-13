# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Trigger Monthly Payroll Run process runs, and the Python that calls them.

The scripts live on the site and move between sites with the process export, so their bodies
are mirrored in SCRIPTS. test_site_scripts_match_this_file catches a site copy that has drifted
from the reviewed one.
"""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, add_months, add_to_date, get_last_day, getdate

from one_fm.overrides.payroll_entry import get_start_end_dates

SCRIPTS = {
	"Trigger Monthly Payroll Run - Compute Payroll Period Date": r'''# The payroll period. Payroll Date (HR and Payroll Additional Settings, 24 today) starts a period: on or after it
# the period runs from last month's payroll date to the day before this month's; before it, one month earlier.
# The Payroll Entry form takes its Monthly start and end dates from payroll_period too
# (one_fm.overrides.payroll_entry.get_start_end_dates through processa_rules.site_rules).


def payroll_period(run_date=None):
	day = frappe.utils.cint(frappe.db.get_single_value("HR and Payroll Additional Settings", "payroll_date"))
	on = frappe.utils.getdate(run_date)
	year, month = on.year, on.month
	if on.day < day:
		month -= 1
		if month == 0:
			year, month = year - 1, 12
	payroll_date = frappe.utils.getdate("{0}-{1:02d}-{2:02d}".format(year, month, day))
	return {
		"start_date": str(frappe.utils.add_months(payroll_date, -1)),
		"end_date": str(frappe.utils.add_days(payroll_date, -1)),
	}


if bpmn_id:
	period = payroll_period()
	result["payroll_start_date"] = period["start_date"]
	result["payroll_end_date"] = period["end_date"]
''',
	"Trigger Monthly Payroll Run - Create Payroll Entry": r'''# One Draft Payroll Entry (Monthly, Basic, default company) for the period computed in the step before.
# Its After Insert starts the Payroll Entry Lifecycle. Safe to run again: an entry already standing for the
# same company, period and type is reused.
company = frappe.db.get_single_value("Global Defaults", "default_company")
start_date = task_data.get("payroll_start_date")
end_date = task_data.get("payroll_end_date")

existing = frappe.db.exists(
	"Payroll Entry",
	{"company": company, "start_date": start_date, "end_date": end_date, "payroll_type": "Basic", "docstatus": ["<", 2]},
)
if existing:
	result["payroll_entry"] = existing
	result["payroll_entry_created"] = False
else:
	company_details = frappe.db.get_value(
		"Company", company, ["default_payroll_payable_account", "cost_center", "default_currency"], as_dict=True
	)
	payroll_entry = frappe.new_doc("Payroll Entry")
	payroll_entry.company = company
	payroll_entry.posting_date = frappe.utils.today()
	payroll_entry.payroll_frequency = "Monthly"
	payroll_entry.payroll_type = "Basic"
	payroll_entry.start_date = start_date
	payroll_entry.end_date = end_date
	payroll_entry.currency = company_details.default_currency
	payroll_entry.exchange_rate = 1
	payroll_entry.payroll_payable_account = company_details.default_payroll_payable_account
	payroll_entry.cost_center = company_details.cost_center
	payroll_entry.insert()
	result["payroll_entry"] = payroll_entry.name
	result["payroll_entry_created"] = True
''',
	"Trigger Monthly Payroll Run - Generate OT Additional Salary": r'''# Overtime pay for the payroll month that ends yesterday (the 24th of last month to the 23rd).
# Every submitted Present attendance with roster type Over-Time (one per employee and day):
# - shift project with an overtime rate: rate * shift duration;
# - otherwise basic hourly wage (basic / 30 / assigned shift hours) * hours worked * the rate from
#   HR and Payroll Additional Settings: working day rate when an Over-Time Working schedule exists,
#   day off rate on a weekly off, public holiday rate on another holiday.
# Each amount is added to one Additional Salary per employee, dated the period end. Missing rates are logged.
# The timer sweep stops after 5 minutes, so the map pass only queues this script on the long queue.

SCRIPT_NAME = "Trigger Monthly Payroll Run - Generate OT Additional Salary"
DAYS_OF_WEEK = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


def create_additional_salary(employee, amount, component, end_date, notes):
	try:
		existing = frappe.db.exists(
			"Additional Salary",
			{"employee": employee, "payroll_date": end_date, "salary_component": component, "docstatus": 1},
		)
		if existing:
			additional_salary = frappe.get_doc("Additional Salary", existing)
			additional_salary.amount += amount
			additional_salary.notes = (additional_salary.notes or "") + notes
			additional_salary.flags.ignore_validate_update_after_submit = True
			additional_salary.save()
		else:
			additional_salary = frappe.new_doc("Additional Salary")
			additional_salary.employee = employee
			additional_salary.salary_component = component
			additional_salary.amount = amount
			additional_salary.payroll_date = end_date
			additional_salary.company = frappe.db.get_single_value("Global Defaults", "default_company")
			additional_salary.overwrite_salary_structure_amount = 1
			additional_salary.notes = notes
			additional_salary.insert()
			additional_salary.submit()
		frappe.db.commit()
	except Exception:
		frappe.log_error(title="Additional Salary - {0}".format(component), message=frappe.get_traceback())


def log(attendance, message):
	frappe.log_error(title="OT Additional Salary - Attendance {0}".format(attendance.name), message=message)


def basic_salary(employee):
	return frappe.db.get_value(
		"Salary Structure Assignment", {"employee": employee, "docstatus": 1}, "base", order_by="from_date desc"
	) or 0


def process_attendance(attendance, rates, component, end_date):
	overtime_duration = attendance.working_hours
	project, project_has_rate, project_rate = None, False, 0
	if attendance.operations_shift:
		project, overtime_duration = frappe.db.get_value(
			"Operations Shift", attendance.operations_shift, ["project", "duration"]
		)
		project_has_rate, project_rate = frappe.db.get_value(
			"Project", {"name": project}, ["has_overtime_rate", "overtime_rate"]
		) or (False, 0)

	if project_has_rate:
		if project_rate > 0:
			amount = round(project_rate * overtime_duration, 3)
			notes = (f"Attendance: {attendance.name} \nProject: {project} \nCalculated based on ot rate set for the project\n"
				f"Project ot rate: {project_rate} \n\n")
			create_additional_salary(attendance.employee, amount, component, end_date, notes)
		else:
			log(attendance, "Overtime rate must be greater than zero for project: {0}".format(project))
		return

	assigned_shift, holiday_list = frappe.db.get_value("Employee", attendance.employee, ["shift", "holiday_list"])
	if not assigned_shift:
		log(attendance, "Shift not set for employee: {0} in the employee record.".format(attendance.employee))
		return
	basic = basic_salary(attendance.employee)
	if not (basic and basic > 0):
		log(attendance, "Basic Salary not set for employee: {0} in the employee record.".format(attendance.employee))
		return

	shift_duration = frappe.db.get_value("Operations Shift", assigned_shift, "duration")
	hourly_wage = round(round(basic / 30, 3) / shift_duration, 3)

	if frappe.db.exists("Employee Schedule", {"employee": attendance.employee, "date": attendance.attendance_date,
			"employee_availability": "Working", "roster_type": "Over-Time"}):
		rate, label, missing = rates["working_day"], "Working day overtime rate", "No Working Day overtime rate set in HR and Payroll Additional Settings."
	elif holiday_list:
		holidays = frappe.get_all(
			"Holiday", filters={"parent": holiday_list, "holiday_date": attendance.attendance_date},
			fields=["description", "weekly_off"], order_by="holiday_date",
		)
		public = [h for h in holidays if not h.weekly_off]
		if holidays and holidays[0].description in DAYS_OF_WEEK:
			rate, label, missing = rates["day_off"], "Day off overtime rate", "No Day Off overtime rate set in HR and Payroll Additional Settings."
		elif public:
			rate, label, missing = rates["public_holiday"], "Public holiday overtime rate", "No Public Holiday overtime rate set in HR and Payroll Additional Settings."
		else:
			return
	else:
		log(attendance, "No basic Employee Schedule or Holiday List found for employee: {0}".format(attendance.employee))
		return

	if not rate > 0:
		log(attendance, missing)
		return
	amount = round(hourly_wage * overtime_duration * rate, 3)
	notes = (f"Attendance: {attendance.name} \nCalculated based on {label} => Basic hourly wage*Duration of worked hours*{label} "
		f"=> {hourly_wage}*{overtime_duration}*{rate} = {amount} \n\n")
	create_additional_salary(attendance.employee, amount, component, end_date, notes)


def generate_ot_additional_salary():
	start_date = frappe.utils.add_to_date(frappe.utils.getdate(), months=-1)
	end_date = frappe.utils.add_days(frappe.utils.add_months(start_date, 1), -1)
	settings = "HR and Payroll Additional Settings"
	component = frappe.db.get_single_value(settings, "overtime_additional_salary_component")
	rates = {
		"working_day": frappe.utils.flt(frappe.db.get_single_value(settings, "working_day_overtime_rate")),
		"day_off": frappe.utils.flt(frappe.db.get_single_value(settings, "day_off_overtime_rate")),
		"public_holiday": frappe.utils.flt(frappe.db.get_single_value(settings, "public_holiday_overtime_rate")),
	}
	attendances = frappe.get_all(
		"Attendance",
		filters={"attendance_date": ["between", [start_date, end_date]], "status": "Present",
			"roster_type": "Over-Time", "docstatus": 1},
		fields=["name", "employee", "attendance_date", "working_hours", "operations_shift"],
		group_by="employee, attendance_date",
	)
	for attendance in attendances:
		process_attendance(attendance, rates, component, end_date)


if task_data.get("in_background"):
	generate_ot_additional_salary()
elif bpmn_id:
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=3600,
		job_id=SCRIPT_NAME,
		deduplicate=True,
		script_name=SCRIPT_NAME,
	)
	result["ot_additional_salary_queued"] = True
''',
	"Trigger Monthly Payroll Run - Generate Sick Leave Deduction": r'''# Paid sick leave deduction for the payroll month that ends yesterday (the 24th of last month to the 23rd).
# Every Approved Leave Application of a paid sick leave type that overlaps the period: the leave days are split
# over the leave type's Leave Payment Breakdown thresholds (counted on the days taken this leave year), and each
# band deducts days * basic / 30 * its deduction percent through its salary component. Days past the last band
# deduct 100% through the leave type's Paid Sick Leave Deduction Salary Component.
# The timer sweep stops after 5 minutes, so the map pass only queues this script on the long queue.

SCRIPT_NAME = "Trigger Monthly Payroll Run - Generate Sick Leave Deduction"


def create_additional_salary(employee, amount, component, end_date, notes):
	try:
		existing = frappe.db.exists(
			"Additional Salary",
			{"employee": employee, "payroll_date": end_date, "salary_component": component, "docstatus": 1},
		)
		if existing:
			additional_salary = frappe.get_doc("Additional Salary", existing)
			additional_salary.amount += amount
			additional_salary.notes = (additional_salary.notes or "") + notes
			additional_salary.flags.ignore_validate_update_after_submit = True
			additional_salary.save()
		else:
			additional_salary = frappe.new_doc("Additional Salary")
			additional_salary.employee = employee
			additional_salary.salary_component = component
			additional_salary.amount = amount
			additional_salary.payroll_date = end_date
			additional_salary.company = frappe.db.get_single_value("Global Defaults", "default_company")
			additional_salary.overwrite_salary_structure_amount = 1
			additional_salary.notes = notes
			additional_salary.insert()
			additional_salary.submit()
		frappe.db.commit()
	except Exception:
		frappe.log_error(title="Additional Salary - {0}".format(component), message=frappe.get_traceback())


def deduct(leave, daily_rate, salary, payment_days, end_date, band=None):
	percentage = 1
	component = leave.deduction_component
	if band:
		percentage = band.salary_deduction_percentage / 100
		component = band.salary_component
	amount = payment_days * daily_rate * percentage
	if amount > 0:
		notes = """
			Leave Application: <b>{0}</b><br>
			Employee Salary: <b>{1}</b><br>
			Daily Rate: <b>{2}</b><br>
			Deduction Days Number: <b>{3}</b><br>
			Deduction Percent: <b>{4}%</b><br/>
			Deduct Amount: <b>{5}</b><br/><br/>
		""".format(leave.name, salary, daily_rate, payment_days, percentage * 100, amount)
		create_additional_salary(leave.employee, amount, component, end_date, notes)


def deduct_for_paid_sick_leave(leave, end_date):
	from hrms.hr.doctype.leave_application.leave_application import get_leave_details

	salary = frappe.db.get_value(
		"Salary Structure Assignment", {"employee": leave.employee, "docstatus": 1}, "base", order_by="from_date desc"
	) or 0
	daily_rate = salary / 30
	details = get_leave_details(leave.employee, end_date)
	applied_days = 0
	if details["leave_allocation"].get(leave.leave_type):
		applied_days = details["leave_allocation"][leave.leave_type]["leaves_taken"]
	if applied_days == 0:
		applied_days = leave.total_leave_days

	bands = frappe.get_doc("Leave Type", leave.leave_type).one_fm_leave_payment_breakdown
	if not bands:
		return
	paid_days, threshold = 0, 0
	for band in bands:
		payment_days = 0
		threshold += band.threshold_days
		if paid_days < leave.total_leave_days:
			if applied_days >= threshold and (applied_days - leave.total_leave_days) < threshold:
				payment_days = threshold - (applied_days - leave.total_leave_days) - paid_days
			elif applied_days <= threshold:
				payment_days = leave.total_leave_days - paid_days
			if payment_days > 0:
				deduct(leave, daily_rate, salary, payment_days, end_date, band)
			paid_days += payment_days
	if leave.total_leave_days - paid_days > 0:
		deduct(leave, daily_rate, salary, leave.total_leave_days - paid_days, end_date)


def generate_sick_leave_deduction():
	start_date = frappe.utils.add_to_date(frappe.utils.getdate(), months=-1)
	end_date = frappe.utils.add_days(frappe.utils.add_months(start_date, 1), -1)
	components = dict(frappe.get_all(
		"Leave Type", filters={"one_fm_is_paid_sick_leave": 1},
		fields=["name", "one_fm_paid_sick_leave_deduction_salary_component"], as_list=True,
	))
	if not components:
		return
	leaves = frappe.get_all(
		"Leave Application",
		filters={"leave_type": ["in", list(components)], "status": "Approved",
			"from_date": ["<=", end_date], "to_date": [">=", start_date]},
		fields=["name", "employee", "leave_type", "total_leave_days"],
		group_by="employee, from_date",
	)
	for leave in leaves:
		leave.deduction_component = components[leave.leave_type]
		deduct_for_paid_sick_leave(leave, end_date)


if task_data.get("in_background"):
	generate_sick_leave_deduction()
elif bpmn_id:
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=3600,
		job_id=SCRIPT_NAME,
		deduplicate=True,
		script_name=SCRIPT_NAME,
	)
	result["sick_leave_deduction_queued"] = True
''',
	"Trigger Monthly Payroll Run - Generate Site Allowance": r'''# Site Allowance for the payroll month that ends yesterday (the 24th of last month to the 23rd).
# Every Operations Site with Include Site Allowance: each employee with Present attendance there gets
# allowance_amount / days in the current month * present days, as an Additional Salary dated the period end.
# A second site for the same employee adds to that Additional Salary.
# The timer sweep stops after 5 minutes, so the map pass only queues this script on the long queue.

SCRIPT_NAME = "Trigger Monthly Payroll Run - Generate Site Allowance"


def create_additional_salary(employee, amount, component, end_date, notes):
	try:
		existing = frappe.db.exists(
			"Additional Salary",
			{"employee": employee, "payroll_date": end_date, "salary_component": component, "docstatus": 1},
		)
		if existing:
			additional_salary = frappe.get_doc("Additional Salary", existing)
			additional_salary.amount += amount
			additional_salary.notes = (additional_salary.notes or "") + notes
			additional_salary.flags.ignore_validate_update_after_submit = True
			additional_salary.save()
		else:
			additional_salary = frappe.new_doc("Additional Salary")
			additional_salary.employee = employee
			additional_salary.salary_component = component
			additional_salary.amount = amount
			additional_salary.payroll_date = end_date
			additional_salary.company = frappe.db.get_single_value("Global Defaults", "default_company")
			additional_salary.overwrite_salary_structure_amount = 1
			additional_salary.notes = notes
			additional_salary.insert()
			additional_salary.submit()
		frappe.db.commit()
	except Exception:
		frappe.log_error(title="Additional Salary - {0}".format(component), message=frappe.get_traceback())


def generate_site_allowance():
	component = frappe.db.get_single_value(
		"HR and Payroll Additional Settings", "site_allowance_additional_salary_component"
	) or "Site Allowance"
	start_date = frappe.utils.add_to_date(frappe.utils.getdate(), months=-1)
	end_date = frappe.utils.add_days(frappe.utils.add_months(start_date, 1), -1)
	no_of_days = frappe.utils.get_last_day(frappe.utils.getdate()).day

	sites = frappe.get_all(
		"Operations Site", filters={"include_site_allowance": 1}, fields=["name", "allowance_amount", "project"]
	)
	for site in sites:
		rows = frappe.get_all(
			"Attendance",
			filters={"site": site.name, "status": "Present", "attendance_date": ["between", [start_date, end_date]]},
			fields=["employee", "count(attendance_date) as count"],
			group_by="employee",
		)
		for row in rows:
			amount = round(int(site.allowance_amount) / no_of_days, 3) * int(row["count"])
			notes = f"Project: {site.project} \nSite: {site.name} \nNumber of days worked: {row['count']} \n\n"
			create_additional_salary(row["employee"], amount, component, end_date, notes)


if task_data.get("in_background"):
	generate_site_allowance()
elif bpmn_id:
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=3600,
		job_id=SCRIPT_NAME,
		deduplicate=True,
		script_name=SCRIPT_NAME,
	)
	result["site_allowance_queued"] = True
''',
}

PREFIX = "Trigger Monthly Payroll Run - "
COMPUTE_SCRIPT = PREFIX + "Compute Payroll Period Date"
GENERATE_SCRIPTS = [PREFIX + "Generate Site Allowance", PREFIX + "Generate OT Additional Salary",
	PREFIX + "Generate Sick Leave Deduction"]


def load(script_name, bpmn_id="test", **task_data):
	"""Run a script the way the Processa engine does; return its namespace and result."""
	result = {}
	namespace = {"frappe": frappe, "_": frappe._, "doc": frappe._dict(), "task_data": task_data, "result": result,
		"context_doctype": "", "context_docname": "", "bpmn_id": bpmn_id}
	exec(SCRIPTS[script_name], namespace)
	return namespace, result


def period_end():
	"""The end date the Generate scripts compute for today."""
	return add_days(add_months(add_to_date(getdate(), months=-1), 1), -1)


class FakeAdditionalSalary:
	def __init__(self, fail=False):
		self.flags = frappe._dict()
		self.amount = 0
		self.notes = ""
		self.fail = fail
		self.calls = []

	def insert(self):
		if self.fail:
			raise frappe.ValidationError("insert refused")
		self.calls.append("insert")

	def submit(self):
		self.calls.append("submit")

	def save(self):
		self.calls.append("save")


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestComputePayrollPeriodDate(FrappeTestCase):
	def payroll_period(self, run_date):
		namespace, _result = load(COMPUTE_SCRIPT, bpmn_id="")
		with patch("frappe.db.get_single_value", return_value=24):
			return namespace["payroll_period"](run_date)

	def test_on_the_payroll_date_the_period_ends_yesterday(self):
		self.assertEqual(self.payroll_period("2026-11-24"), {"start_date": "2026-10-24", "end_date": "2026-11-23"})

	def test_in_january_before_the_payroll_date_it_goes_back_a_year(self):
		self.assertEqual(self.payroll_period("2026-01-10"), {"start_date": "2025-11-24", "end_date": "2025-12-23"})

	def test_the_map_pass_sets_the_period_in_task_data(self):
		with patch("frappe.db.get_single_value", return_value=24):
			_namespace, result = load(COMPUTE_SCRIPT)
		self.assertTrue(result["payroll_start_date"] < result["payroll_end_date"])

	def test_outside_the_map_it_only_defines_the_rule(self):
		_namespace, result = load(COMPUTE_SCRIPT, bpmn_id="")
		self.assertEqual(result, {})


class TestGenerateScriptsQueueThemselves(FrappeTestCase):
	def test_the_map_pass_only_queues_the_script(self):
		for name in GENERATE_SCRIPTS:
			with patch("frappe.enqueue") as enqueue, patch("frappe.get_all") as get_all:
				load(name)
			get_all.assert_not_called()
			enqueue.assert_called_once()
			self.assertEqual(enqueue.call_args.args[0], "one_fm.grd.processa.run_server_script_in_background")
			self.assertEqual(enqueue.call_args.kwargs["script_name"], name)
			self.assertEqual(enqueue.call_args.kwargs["queue"], "long")


class TestGenerateSiteAllowance(FrappeTestCase):
	def run_script(self, salary, exists):
		sites = [frappe._dict(name="S1", allowance_amount=30, project="P1"),
			frappe._dict(name="S2", allowance_amount=60, project="P1")]

		def get_all(doctype, **kwargs):
			return sites if doctype == "Operations Site" else [{"employee": "E1", "count": 2}]

		with patch("frappe.get_all", side_effect=get_all), \
				patch("frappe.db.get_single_value", return_value="Site Allowance"), \
				patch("frappe.db.exists", side_effect=exists), \
				patch("frappe.new_doc", return_value=salary), patch("frappe.get_doc", return_value=salary), \
				patch("frappe.db.commit"), patch("frappe.log_error") as log_error:
			load(PREFIX + "Generate Site Allowance", in_background=True)
		return log_error

	def test_two_sites_add_to_one_additional_salary_dated_the_period_end(self):
		salary = FakeAdditionalSalary()
		self.run_script(salary, exists=[None, "AS-1"])
		days = get_last_day(getdate()).day
		self.assertEqual(salary.calls, ["insert", "submit", "save"])
		self.assertEqual(salary.employee, "E1")
		self.assertEqual(salary.payroll_date, period_end())
		self.assertAlmostEqual(salary.amount, round(30 / days, 3) * 2 + round(60 / days, 3) * 2)
		self.assertTrue(salary.flags.ignore_validate_update_after_submit)
		self.assertIn("Site: S2", salary.notes)

	def test_a_failing_insert_is_logged(self):
		log_error = self.run_script(FakeAdditionalSalary(fail=True), exists=[None, None])
		self.assertEqual(log_error.call_count, 2)
		self.assertEqual(log_error.call_args.kwargs["title"], "Additional Salary - Site Allowance")


class TestGenerateOTAdditionalSalary(FrappeTestCase):
	RATES = {"working_day": 1.5, "day_off": 2, "public_holiday": 3}

	def process(self, attendance, rates=None, schedule=False, holidays=None, project_rate=None):
		namespace, _result = load(PREFIX + "Generate OT Additional Salary", bpmn_id="")
		created = []
		namespace["create_additional_salary"] = lambda *args: created.append(args)

		def get_value(doctype, filters=None, fieldname=None, *args, **kwargs):
			if doctype == "Operations Shift":
				return ("P1", 8) if isinstance(fieldname, list) else 8
			if doctype == "Project":
				return project_rate
			if doctype == "Employee":
				return ("SH1", "HL1")
			if doctype == "Salary Structure Assignment":
				return 300

		with patch("frappe.db.get_value", side_effect=get_value), \
				patch("frappe.db.exists", return_value=schedule), \
				patch("frappe.get_all", return_value=holidays or []), \
				patch("frappe.log_error") as log_error:
			namespace["process_attendance"](attendance, rates or self.RATES, "Overtime", "2026-11-23")
		return created, log_error

	def attendance(self, operations_shift=None):
		return frappe._dict(name="ATT-1", employee="E1", attendance_date="2026-11-10", working_hours=4,
			operations_shift=operations_shift)

	def test_project_rate_times_shift_duration(self):
		created, _log = self.process(self.attendance("OS1"), project_rate=(1, 2.5))
		self.assertEqual(created[0][:2], ("E1", 20.0))

	def test_working_day_rate(self):
		# basic hourly wage = 300 / 30 / 8 = 1.25
		created, _log = self.process(self.attendance(), schedule=True)
		self.assertEqual(created[0][:2], ("E1", 7.5))

	def test_day_off_rate(self):
		created, _log = self.process(self.attendance(), holidays=[frappe._dict(description="Friday", weekly_off=1)])
		self.assertEqual(created[0][:2], ("E1", 10.0))

	def test_public_holiday_rate(self):
		created, _log = self.process(self.attendance(), holidays=[frappe._dict(description="National Day", weekly_off=0)])
		self.assertEqual(created[0][:2], ("E1", 15.0))

	def test_a_zero_rate_is_logged(self):
		rates = dict(self.RATES, working_day=0)
		created, log_error = self.process(self.attendance(), rates=rates, schedule=True)
		self.assertEqual(created, [])
		log_error.assert_called_once_with(title="OT Additional Salary - Attendance ATT-1",
			message="No Working Day overtime rate set in HR and Payroll Additional Settings.")


class TestGenerateSickLeaveDeduction(FrappeTestCase):
	def test_a_leave_across_two_bands_makes_two_additional_salaries(self):
		namespace, _result = load(PREFIX + "Generate Sick Leave Deduction", bpmn_id="")
		created = []
		namespace["create_additional_salary"] = lambda *args: created.append(args)
		bands = [frappe._dict(threshold_days=5, salary_deduction_percentage=25, salary_component="Sick 25"),
			frappe._dict(threshold_days=10, salary_deduction_percentage=50, salary_component="Sick 50")]
		leave = frappe._dict(name="LA-1", employee="E1", leave_type="Sick Leave", total_leave_days=10,
			deduction_component="Sick 100")

		with patch("frappe.db.get_value", return_value=300), \
				patch("hrms.hr.doctype.leave_application.leave_application.get_leave_details",
					return_value={"leave_allocation": {"Sick Leave": {"leaves_taken": 10}}}), \
				patch("frappe.get_doc", return_value=frappe._dict(one_fm_leave_payment_breakdown=bands)):
			namespace["deduct_for_paid_sick_leave"](leave, "2026-11-23")

		self.assertEqual([(c[1], c[2]) for c in created], [(12.5, "Sick 25"), (25.0, "Sick 50")])


class TestCreatePayrollEntry(FrappeTestCase):
	def run_script(self, existing):
		entry = MagicMock(name="PE-NEW")
		entry.name = "PE-NEW"
		company = frappe._dict(default_payroll_payable_account="Payroll Payable", cost_center="Main",
			default_currency="KWD")
		with patch("frappe.db.get_single_value", return_value="ONE FM"), \
				patch("frappe.db.exists", return_value=existing), \
				patch("frappe.db.get_value", return_value=company), \
				patch("frappe.new_doc", return_value=entry) as new_doc:
			_namespace, result = load(PREFIX + "Create Payroll Entry",
				payroll_start_date="2026-10-24", payroll_end_date="2026-11-23")
		return entry, new_doc, result

	def test_inserts_one_draft_monthly_basic_entry(self):
		entry, _new_doc, result = self.run_script(existing=None)
		entry.insert.assert_called_once_with()
		entry.submit.assert_not_called()
		self.assertEqual((entry.payroll_frequency, entry.payroll_type), ("Monthly", "Basic"))
		self.assertEqual((entry.start_date, entry.end_date), ("2026-10-24", "2026-11-23"))
		self.assertEqual(result, {"payroll_entry": "PE-NEW", "payroll_entry_created": True})

	def test_a_second_run_reuses_the_standing_entry(self):
		_entry, new_doc, result = self.run_script(existing="PE-1")
		new_doc.assert_not_called()
		self.assertEqual(result, {"payroll_entry": "PE-1", "payroll_entry_created": False})


class TestGetStartEndDates(FrappeTestCase):
	"""get_start_end_dates is a thin caller of the Compute Payroll Period Date script."""

	def test_throws_naming_the_script_when_it_is_missing(self):
		with patch("one_fm.one_fm.processa_rules.site_rules", return_value=None) as site_rules:
			with self.assertRaises(frappe.ValidationError) as caught:
				get_start_end_dates("Monthly")
		site_rules.assert_called_once_with(COMPUTE_SCRIPT)
		self.assertIn(COMPUTE_SCRIPT, str(caught.exception))

	def test_monthly_returns_the_period_the_script_computes(self):
		period = {"start_date": "2026-10-24", "end_date": "2026-11-23"}
		with patch("one_fm.one_fm.processa_rules.site_rules", return_value={"payroll_period": lambda: period}) as site_rules:
			result = get_start_end_dates("Monthly")
		site_rules.assert_called_once_with(COMPUTE_SCRIPT)
		self.assertEqual(result.start_date, "2026-10-24")
		self.assertEqual(result.end_date, "2026-11-23")

	def test_other_frequencies_return_no_dates_and_do_not_call_the_rule(self):
		def fail():
			raise AssertionError("payroll_period must only run for Monthly")

		with patch("one_fm.one_fm.processa_rules.site_rules", return_value={"payroll_period": fail}):
			result = get_start_end_dates("Weekly")
		self.assertIsNone(result.start_date)
		self.assertIsNone(result.end_date)
