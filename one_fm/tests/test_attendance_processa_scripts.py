# Copyright (c) 2027, ONE FM and Contributors
# See license.txt
"""The Server Scripts of the Attendance Lifecycle process, and the Attendance class that calls them.

The scripts live on the site and move between sites with the process export, so their bodies are
mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted.
"""

from unittest.mock import patch

import frappe
from frappe.model.base_document import get_controller
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_months, flt, get_first_day, getdate

from one_fm.overrides.attendance import AttendanceOverride

SCRIPTS = {
	"Validate Check Status Rules": """# Attendance rule: allowed statuses, active employee, date after joining. The Attendance form runs
# check_status_rules on every save, so a wrong row is refused. The map step runs it on a holiday row before paying.
from erpnext.controllers.status_updater import validate_status
from hrms.hr.utils import validate_active_employee

ALLOWED_STATUSES = [
    "Present", "Absent", "On Leave", "Half Day", "Work From Home", "Day Off", "Holiday", "On Hold",
    "Client Day Off", "Medical Appointment", "Fingerprint Appointment", "Client Interview",
]


def check_status_rules(doc):
    validate_status(doc.status, ALLOWED_STATUSES)
    validate_active_employee(doc.employee)
    doc.validate_attendance_date()
    doc.validate_employee_status()


if bpmn_id:
    try:
        check_status_rules(doc)
    except frappe.ValidationError as error:
        frappe.throw(str(error))  # only a plain message refuses the submit; other error types stop the map
""",
	"Validate Block Duplicates": """# Attendance rule: one submitted row per employee, day, shift and roster type, and no two rows of one roster type
# with overlapping shifts. A Basic row and an Over-Time row on one day are both allowed.
from hrms.hr.doctype.attendance.attendance import DuplicateAttendanceError, OverlappingShiftAttendanceError
from hrms.hr.doctype.shift_assignment.shift_assignment import has_overlapping_timings


def check_duplicates(doc):
    same_day = frappe.get_all(
        "Attendance",
        filters={
            "employee": doc.employee,
            "attendance_date": doc.attendance_date,
            "docstatus": ["<", 2],
            "name": ["!=", doc.name or ""],
        },
        fields=["name", "shift", "roster_type", "docstatus"],
    )
    for row in same_day:
        if (row.roster_type or "") != (doc.roster_type or ""):
            continue
        link = frappe.utils.get_link_to_form("Attendance", row.name)
        if (row.shift or "") == (doc.shift or ""):
            if row.docstatus == 1:
                frappe.throw(
                    _("Attendance for employee {0} is already marked for the date {1}: {2} : {3}").format(
                        frappe.bold(doc.employee), frappe.bold(doc.attendance_date), link, doc.roster_type
                    ),
                    title=_("Duplicate Attendance"),
                    exc=DuplicateAttendanceError,
                )
        elif row.shift and doc.shift and has_overlapping_timings(doc.shift, row.shift):
            frappe.throw(
                _("Attendance for employee {0} is already marked for an overlapping shift {1}: {2}").format(
                    frappe.bold(doc.employee), frappe.bold(row.shift), link
                ),
                title=_("Overlapping Shift Attendance"),
                exc=OverlappingShiftAttendanceError,
            )


if bpmn_id:
    try:
        check_duplicates(doc)
    except frappe.ValidationError as error:
        frappe.throw(str(error))  # only a plain message refuses the submit; other error types stop the map
""",
	"Validate Check Leave And Hours": """# Attendance rule: approved leave sets the status, a worked day needs hours, Work From Home is Basic roster.
# editable_after_submit says which fields a role may still change on a submitted row.
HOURS_REQUIRED_FOR = ("Present", "Work From Home")
EDITABLE_AFTER_SUBMIT = {"Payroll Operator": ("status", "working_hours")}


def check_leave_and_hours(doc):
    doc.check_leave_record()
    if doc.status in HOURS_REQUIRED_FOR:
        if not doc.working_hours:
            frappe.throw(_("Working hours is required."))
        if doc.working_hours <= 0:
            frappe.throw(_("Working hours must be greater than 0 if status is Present or Work From Home."))
    if doc.status == "Work From Home":
        doc.roster_type = "Basic"


def editable_after_submit(roles):
    return {field for role in roles for field in EDITABLE_AFTER_SUBMIT.get(role, ())}


if bpmn_id:
    check_leave_and_hours(doc)
""",
	"Before Save Fill Shift Details": """# Attendance rule: a Present row without a shift assignment takes the employee's active Basic assignment of the day.
# The Attendance form runs fill_shift_details before every save.
NO_HOURS_FOR = ("Holiday", "Day Off", "Absent")


def fill_shift_details(doc):
    if not doc.shift_assignment and doc.status == "Present":
        assignment = frappe.db.get_value(
            "Shift Assignment",
            {
                "employee": doc.employee,
                "start_date": doc.attendance_date,
                "status": "Active",
                "roster_type": "Basic",
                "docstatus": 1,
            },
            ["name", "shift_type", "shift", "site"],
            as_dict=True,
            order_by="creation desc",
        )
        if assignment:
            doc.shift_assignment = assignment.name
            doc.shift = assignment.shift_type
            doc.operations_shift = assignment.shift
            doc.site = assignment.site
    if doc.attendance_request and not doc.working_hours and doc.shift and doc.status not in NO_HOURS_FOR:
        doc.working_hours = frappe.db.get_value("Shift Type", doc.shift, "duration")


if bpmn_id:
    # The save already filled the row. This only reports what the payment step will use.
    fill_shift_details(doc)
    result["shift_assignment"] = doc.shift_assignment
""",
	"After Insert Set Day Off OT Relief": '''# Attendance rule: a new row takes Day Off OT from the roster and the relief flags from its Shift Assignment.
# The Attendance form runs set_day_off_ot_and_relief after every insert, the scheduler's rows included.
# correction_refusal holds the rules of the Attendance Correction button (Day Off OT on a submitted row).
RELIEF_FLAGS = ("custom_is_day_off_reliever", "custom_is_weekend_reliever", "custom_is_annual_leave_reliever")
CORRECTION_ROLE = "Payroll Operator"
CORRECTION_ROSTER_TYPE = "Basic"
CORRECTION_MONTHS_AFTER = 1


def set_day_off_ot_and_relief(doc):
    values = {}
    if doc.shift_assignment:
        day_off_ot = frappe.db.get_value(
            "Employee Schedule",
            {"employee": doc.employee, "date": doc.attendance_date, "roster_type": doc.roster_type},
            "day_off_ot",
            order_by="creation desc",
        )
        if day_off_ot:
            values["day_off_ot"] = day_off_ot
    assignment = doc.shift_assignment or frappe.db.get_value(
        "Shift Assignment",
        {
            "employee": doc.employee,
            "start_date": doc.attendance_date,
            "roster_type": doc.roster_type or "Basic",
            "docstatus": 1,
        },
        order_by="creation desc",
    )
    if assignment:
        flags = frappe.db.get_value("Shift Assignment", assignment, list(RELIEF_FLAGS), as_dict=True) or {}
        values.update({field: 1 for field in RELIEF_FLAGS if flags.get(field)})
    values = {field: value for field, value in values.items() if doc.get(field) != value}
    if values:
        doc.db_set(values)


def correction_refusal(doc, roles):
    """Why this row cannot be corrected now, or None."""
    if CORRECTION_ROLE not in roles:
        return _("Only a {0} can correct Attendance.").format(CORRECTION_ROLE)
    if doc.docstatus != 1:
        return _("Attendance Correction is only allowed on submitted Attendance records.")
    if doc.roster_type != CORRECTION_ROSTER_TYPE:
        return _("Attendance Correction is only allowed for the {0} roster type.").format(CORRECTION_ROSTER_TYPE)
    if doc.custom_correction_reason:
        return _("This Attendance has already been corrected.")
    last_day = frappe.utils.get_last_day(frappe.utils.add_months(doc.attendance_date, CORRECTION_MONTHS_AFTER))
    if frappe.utils.getdate() > last_day:
        return _("The correction window for this Attendance has closed.")


if bpmn_id:
    set_day_off_ot_and_relief(doc)
''',
	"On Submit Manage Holiday Pay": """# Holiday pay: a row worked on a public holiday (not a weekly off) earns Additional Salary for its hours, unless the
# site pays a site allowance, and a compensatory leave day when the status is Present.
# Attendance asks holiday_pay_applies on submit and on cancel, and starts the map only when it says yes.
# Safe to run again: what this row already earned is found first and never created twice.
from hrms.hr.utils import get_holidays_for_employee

NOT_WORKED = ("Absent", "On Leave")
LEAVE_DAY_FOR = ("Present",)
DEFAULT_SHIFT_HOURS = 8
DAYS_IN_MONTH = 30
RATE = 1.5 * 2


def worked_holiday(doc):
    if doc.status in NOT_WORKED:
        return None
    holidays = get_holidays_for_employee(doc.employee, doc.attendance_date, doc.attendance_date, only_non_weekly=True)
    return holidays[0] if holidays else None


def own_salary(doc):
    return {"ref_doctype": "Attendance", "ref_docname": doc.name, "docstatus": ["!=", 2]}


def holiday_pay_applies(doc):
    if doc.docstatus == 2 and frappe.db.exists("Additional Salary", own_salary(doc)):
        return True
    return bool(worked_holiday(doc))


def setting(field, message):
    value = frappe.db.get_single_value("HR and Payroll Additional Settings", field)
    if not value:
        frappe.throw(message)
    return value


def pays_site_allowance(doc):
    site = frappe.db.get_value(
        "Employee Schedule",
        {"employee": doc.employee, "date": doc.attendance_date, "employee_availability": "Working"},
        "site",
        order_by="creation desc",
    )
    return bool(site and frappe.db.get_value("Operations Site", site, "include_site_allowance"))


def amount_for(doc):
    if not (doc.in_time and doc.out_time):
        return 0
    hours = frappe.utils.time_diff_in_hours(doc.out_time, doc.in_time)
    basic = frappe.db.get_value("Employee", doc.employee, "one_fm_basic_salary") or 0
    shift_hours = frappe.db.get_value("Shift Type", doc.shift, "duration") if doc.shift else DEFAULT_SHIFT_HOURS
    return hours * basic / (DAYS_IN_MONTH * shift_hours) * RATE if shift_hours else 0


def pay_salary(doc, component, note):
    same_day = {"employee": doc.employee, "payroll_date": doc.attendance_date, "salary_component": component,
        "ref_docname": ["is", "not set"], "docstatus": ["!=", 2]}  # rows the old code paid carry no reference
    exists = frappe.db.exists("Additional Salary", own_salary(doc)) or frappe.db.exists("Additional Salary", same_day)
    if exists:
        return exists
    amount = amount_for(doc)
    if amount <= 0:
        return None
    salary = frappe.get_doc({
        "doctype": "Additional Salary",
        "employee": doc.employee,
        "payroll_date": doc.attendance_date,
        "salary_component": component,
        "amount": amount,
        "overwrite_salary_structure_amount": 0,
        "notes": note,
        "ref_doctype": "Attendance",
        "ref_docname": doc.name,
    })
    salary.insert(ignore_permissions=True)  # the person who submits Attendance has no right on Additional Salary
    salary.submit()
    return salary.name


def give_leave_day(doc, leave_type, note):
    day = doc.attendance_date
    exists = frappe.db.exists("Compensatory Leave Request", {
        "employee": doc.employee, "leave_type": leave_type, "docstatus": ["!=", 2],
        "work_from_date": ["<=", day], "work_end_date": [">=", day],
    })
    if exists:
        return exists
    leave = frappe.get_doc({
        "doctype": "Compensatory Leave Request",
        "employee": doc.employee,
        "work_from_date": day,
        "work_end_date": day,
        "reason": note,
        "leave_type": leave_type,
    })
    leave.insert(ignore_permissions=True)
    leave.submit()
    return leave.name


if bpmn_id:
    holiday = worked_holiday(doc)
    if holiday and doc.docstatus == 1:
        component = setting("holiday_additional_salary_component",
            _("Please Contact HRD to configure Salary Component for Holiday Additional Salary !!"))
        leave_type = setting("holiday_compensatory_leave_type",
            _("Please Contact HRD to configure Leave Type for Holiday Compensatory Leave Request !!"))
        note = _("Worked on {0}").format(holiday.description)
        try:
            if not pays_site_allowance(doc):
                result["additional_salary"] = pay_salary(doc, component, note)
            if doc.status in LEAVE_DAY_FOR:
                result["compensatory_leave_request"] = give_leave_day(doc, leave_type, note)
        except frappe.ValidationError as error:
            # A plain message refuses the submit and undoes both. Other error types would stop the map half done.
            frappe.throw(str(error))
""",
	"On Cancel Reverse Holiday Pay": """# Take back what a cancelled holiday row earned. Safe to run again: only submitted records are cancelled.
component = frappe.db.get_single_value("HR and Payroll Additional Settings", "holiday_additional_salary_component")
leave_type = frappe.db.get_single_value("HR and Payroll Additional Settings", "holiday_compensatory_leave_type")
day = doc.attendance_date

# The day's other submitted rows, for example Over-Time beside Basic, keep what they earned.
others = frappe.get_all(
    "Attendance",
    filters={"employee": doc.employee, "attendance_date": day, "docstatus": 1, "name": ["!=", doc.name],
        "status": ["not in", ["Absent", "On Leave"]]},
    fields=["name", "status"],
)

salaries = frappe.get_all(
    "Additional Salary", filters={"ref_doctype": "Attendance", "ref_docname": doc.name, "docstatus": 1}, pluck="name"
)
if component and not salaries and not others:
    # Rows paid before this map carry no reference.
    salaries = frappe.get_all(
        "Additional Salary",
        filters={"employee": doc.employee, "payroll_date": day, "salary_component": component,
            "ref_docname": ["is", "not set"], "docstatus": 1},
        pluck="name",
    )
leaves = []
if leave_type and not any(row.status == "Present" for row in others):
    leaves = frappe.get_all(
        "Compensatory Leave Request",
        filters={"employee": doc.employee, "leave_type": leave_type, "work_from_date": day, "work_end_date": day,
            "docstatus": 1},
        pluck="name",
    )

try:
    for doctype, names in (("Additional Salary", salaries), ("Compensatory Leave Request", leaves)):
        for name in names:
            record = frappe.get_doc(doctype, name)
            record.flags.ignore_permissions = True  # the person who cancels Attendance has no right on these
            record.cancel()
except frappe.ValidationError as error:
    # A plain message refuses the cancel and undoes everything. Other error types would stop the map half done.
    frappe.throw(str(error))

result["cancelled_additional_salary"] = salaries
result["cancelled_compensatory_leave"] = leaves
""",
}

DAY = "2099-02-03"
EMPLOYEE = "_T-ATT-RULES"
ALL_STATUSES = (
	"Present", "Absent", "On Leave", "Half Day", "Work From Home", "Day Off", "Holiday", "On Hold",
	"Client Day Off", "Medical Appointment", "Fingerprint Appointment", "Client Interview",
)


def load(script_name, doc=None, bpmn_id=""):
	"""The names a script defines. With a bpmn_id it also takes its map step on the document."""
	namespace = {
		"frappe": frappe,
		"_": frappe._,
		"doc": doc or frappe._dict(),
		"task_data": {},
		"result": {},
		"context_doctype": "Attendance",
		"context_docname": doc.name if doc else "",
		"bpmn_id": bpmn_id,
	}
	exec(SCRIPTS[script_name], namespace)
	return namespace


def use_test_scripts():
	"""Serve the rule scripts from this file, so the tests do not depend on the site's copies."""
	return patch("one_fm.one_fm.processa_rules.site_rules", side_effect=load)


def attendance(name="_T-ATT-1", insert=False, **values):
	doc = frappe.get_doc({
		"doctype": "Attendance",
		"name": name,
		"employee": EMPLOYEE,
		"attendance_date": getdate(DAY),
		"status": "Present",
		"roster_type": "Basic",
		"working_hours": 8,
		"docstatus": 1,
		**values,
	})
	if insert:
		doc.db_insert()
	return doc


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestSaveRules(FrappeTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)

	def test_every_used_status_is_allowed_and_others_are_not(self):
		rules = load("Validate Check Status Rules")
		rules["validate_active_employee"] = lambda employee: None
		for status in ALL_STATUSES:
			rules["check_status_rules"](attendance(status=status))
		with self.assertRaises(frappe.ValidationError):
			rules["check_status_rules"](attendance(status="Sick"))

	def test_duplicate_only_within_one_roster_type(self):
		check = load("Validate Block Duplicates")["check_duplicates"]
		attendance("_T-ATT-OLD", insert=True)
		with self.assertRaises(load("Validate Block Duplicates")["DuplicateAttendanceError"]):
			check(attendance())
		check(attendance(roster_type="Over-Time"))
		check(attendance("_T-ATT-OLD"))

	def test_overlapping_shift_is_refused(self):
		rules = load("Validate Block Duplicates")
		attendance("_T-ATT-OLD", insert=True, shift="_T Morning")
		rules["has_overlapping_timings"] = lambda *shifts: False
		rules["check_duplicates"](attendance(shift="_T Noon"))
		rules["has_overlapping_timings"] = lambda *shifts: True
		with self.assertRaises(rules["OverlappingShiftAttendanceError"]):
			rules["check_duplicates"](attendance(shift="_T Noon"))

	def test_hours_and_work_from_home(self):
		check = load("Validate Check Leave And Hours")["check_leave_and_hours"]
		for status in ("Present", "Work From Home"):
			for hours in (0, -1):
				with self.assertRaises(frappe.ValidationError):
					check(attendance(status=status, working_hours=hours))
		check(attendance(status="Absent", working_hours=0))
		doc = attendance(status="Work From Home", roster_type="Over-Time")
		check(doc)
		self.assertEqual(doc.roster_type, "Basic")

	def test_present_row_takes_the_basic_shift_assignment(self):
		frappe.get_doc({
			"doctype": "Shift Assignment", "name": "_T-ATT-SA", "employee": EMPLOYEE, "start_date": DAY,
			"roster_type": "Basic", "status": "Active", "docstatus": 1, "shift_type": "_T Morning",
			"shift": "_T Shift", "site": "_T Site",
		}).db_insert()
		fill = load("Before Save Fill Shift Details")["fill_shift_details"]
		doc, absent = attendance(), attendance(status="Absent")
		fill(doc)
		fill(absent)
		self.assertEqual(
			(doc.shift_assignment, doc.shift, doc.operations_shift, doc.site),
			("_T-ATT-SA", "_T Morning", "_T Shift", "_T Site"),
		)
		self.assertFalse(absent.shift_assignment)

	def test_attendance_request_row_takes_the_hours_of_its_shift(self):
		shift = frappe.db.get_value("Shift Type", {"duration": [">", 0]}, ["name", "duration"], as_dict=True)
		if not shift:
			self.skipTest("no Shift Type with a duration on this site")
		doc = attendance(attendance_request="_T-AR", working_hours=0, shift=shift.name, shift_assignment="_T-ATT-SA")
		load("Before Save Fill Shift Details")["fill_shift_details"](doc)
		self.assertEqual(doc.working_hours, shift.duration)


class TestCorrectionRules(FrappeTestCase):
	def refusal(self, roles=("Payroll Operator",), **values):
		doc = attendance(**{"attendance_date": getdate(), **values})
		return load("After Insert Set Day Off OT Relief")["correction_refusal"](doc, roles)

	def test_allowed_until_the_end_of_the_next_month(self):
		self.assertIsNone(self.refusal())
		self.assertIsNone(self.refusal(attendance_date=get_first_day(add_months(getdate(), -1))))
		self.assertTrue(self.refusal(attendance_date=get_first_day(add_months(getdate(), -3))))

	def test_refused_rows_and_roles(self):
		self.assertTrue(self.refusal(roles=("HR User",)))
		self.assertTrue(self.refusal(docstatus=0))
		self.assertTrue(self.refusal(roster_type="Over-Time"))
		self.assertTrue(self.refusal(custom_correction_reason="done"))


class TestHolidayPay(FrappeTestCase):
	def setUp(self):
		self.holidays = [frappe._dict(description="Eid", holiday_date=getdate(DAY))]
		self.settings = {"holiday_additional_salary_component": "_T Pay", "holiday_compensatory_leave_type": "_T Leave"}
		patches = [
			patch("hrms.hr.utils.get_holidays_for_employee", side_effect=lambda *a, **k: self.holidays),
			patch.object(frappe.db, "get_single_value", side_effect=lambda doctype, field, *a, **k: self.settings.get(field)),
		]
		# Only the salary and leave records are faked: their own HRMS checks need a full payroll setup.
		for doctype in ("Additional Salary", "Compensatory Leave Request"):
			controller = get_controller(doctype)
			patches += [
				patch.object(controller, "insert", lambda doc, **k: (doc.set_new_name(), doc.db_insert()), create=True),
				patch.object(controller, "submit", lambda doc: doc.db_set("docstatus", 1), create=True),
				patch.object(controller, "cancel", lambda doc: doc.db_set("docstatus", 2), create=True),
			]
		for p in patches:
			p.start()
			self.addCleanup(p.stop)
		self.addCleanup(frappe.db.rollback)
		frappe.get_doc({"doctype": "Employee", "name": EMPLOYEE, "employee_name": EMPLOYEE, "one_fm_basic_salary": 240}).db_insert()

	def row(self, name="_T-ATT-1", hours=8, **values):
		return attendance(name, insert=True, in_time=f"{DAY} 08:00:00", out_time=f"{DAY} {8 + hours:02}:00:00", **values)

	def pay(self, doc):
		return load("On Submit Manage Holiday Pay", doc, "test")["result"]

	def reverse(self, doc):
		doc.db_set("docstatus", 2)
		return load("On Cancel Reverse Holiday Pay", doc, "test")["result"]

	def salaries(self):
		return frappe.get_all(
			"Additional Salary", filters={"employee": EMPLOYEE, "docstatus": 1}, fields=["amount", "ref_docname"], order_by="amount desc"
		)

	def leave_days(self):
		return frappe.db.count("Compensatory Leave Request", {"employee": EMPLOYEE, "docstatus": 1})

	def test_pays_once_and_reverses_once(self):
		doc = self.row()
		self.pay(doc)
		self.pay(doc)
		self.assertEqual([(flt(s.amount), s.ref_docname) for s in self.salaries()], [(24, doc.name)])
		self.assertEqual(self.leave_days(), 1)
		self.reverse(doc)
		self.assertEqual((self.salaries(), self.leave_days()), ([], 0))
		self.assertEqual(self.reverse(doc)["cancelled_additional_salary"], [])

	def test_basic_beside_over_time(self):
		basic = self.row()
		overtime = self.row("_T-ATT-2", hours=4, roster_type="Over-Time")
		self.pay(basic)
		self.pay(overtime)
		self.assertEqual([flt(s.amount) for s in self.salaries()], [24, 12])
		self.assertEqual(self.leave_days(), 1)
		self.reverse(overtime)
		self.assertEqual([s.ref_docname for s in self.salaries()], [basic.name])
		self.assertEqual(self.leave_days(), 1)

	def test_salary_without_a_reference_is_found(self):
		frappe.get_doc({
			"doctype": "Additional Salary", "name": "_T-OLD-AS", "employee": EMPLOYEE, "payroll_date": DAY,
			"salary_component": "_T Pay", "amount": 24, "docstatus": 1,
		}).db_insert()
		doc = self.row()
		self.assertEqual(self.pay(doc)["additional_salary"], "_T-OLD-AS")
		self.assertEqual(len(self.salaries()), 1)
		self.assertEqual(self.reverse(doc)["cancelled_additional_salary"], ["_T-OLD-AS"])

	def test_site_allowance_gives_the_leave_day_only(self):
		frappe.get_doc({"doctype": "Operations Site", "name": "_T Allowance Site", "include_site_allowance": 1}).db_insert()
		frappe.get_doc({
			"doctype": "Employee Schedule", "name": "_T-ATT-ES", "employee": EMPLOYEE, "date": DAY,
			"roster_type": "Basic", "employee_availability": "Working", "site": "_T Allowance Site",
		}).db_insert()
		self.pay(self.row())
		self.assertEqual((self.salaries(), self.leave_days()), ([], 1))

	def test_missing_setting_refuses_and_pays_nothing(self):
		for field in list(self.settings):
			value = self.settings.pop(field)
			with self.assertRaises(frappe.ValidationError):
				self.pay(attendance(in_time=f"{DAY} 08:00:00", out_time=f"{DAY} 16:00:00"))
			self.settings[field] = value
		self.assertEqual((self.salaries(), self.leave_days()), ([], 0))

	def test_when_holiday_pay_applies(self):
		applies = load("On Submit Manage Holiday Pay")["holiday_pay_applies"]
		self.assertTrue(applies(attendance()))
		self.assertFalse(applies(attendance(status="Absent")))
		self.assertFalse(applies(attendance(status="On Leave")))
		self.holidays = []
		self.assertFalse(applies(attendance()))


class TestAttendanceClass(FrappeTestCase):
	"""The class only calls the rules."""

	def start_calls(self, doc, method, holidays):
		with (
			use_test_scripts(),
			patch("hrms.hr.utils.get_holidays_for_employee", return_value=holidays),
			patch("processa.processa_engine.instances.starting.start_process") as start_process,
		):
			getattr(doc, method)()
		return [call.args for call in start_process.call_args_list]

	def test_map_starts_only_for_a_worked_holiday(self):
		holiday = [frappe._dict(description="Eid")]
		started = [("Attendance Lifecycle - v1", "Attendance", "_T-ATT-1")]
		self.assertEqual(self.start_calls(attendance(), "on_submit", holiday), started)
		self.assertEqual(self.start_calls(attendance(docstatus=2), "on_cancel", holiday), started)
		self.assertEqual(self.start_calls(attendance(), "on_submit", []), [])
		self.assertEqual(self.start_calls(attendance(status="Absent"), "on_submit", holiday), [])

	def test_missing_script_refuses_and_names_it(self):
		steps = {
			"validate": "Validate Check Status Rules",
			"before_save": "Before Save Fill Shift Details",
			"after_insert": "After Insert Set Day Off OT Relief",
			"on_submit": "On Submit Manage Holiday Pay",
		}
		for method, script_name in steps.items():
			with patch("one_fm.one_fm.processa_rules.site_rules", return_value=None):
				with self.assertRaisesRegex(frappe.ValidationError, script_name):
					getattr(attendance(), method)()

	def test_onload_shows_the_correction_button_by_the_rule(self):
		with use_test_scripts():
			for values, expected in (({}, True), ({"roster_type": "Over-Time"}, False)):
				doc = attendance(attendance_date=getdate(), **values)
				doc.onload()
				self.assertEqual(doc.get_onload("can_correct"), expected)

	def test_only_a_payroll_operator_edits_hours_after_submit(self):
		self.addCleanup(frappe.db.rollback)
		attendance(insert=True)
		changed = attendance(working_hours=6)
		# The Property Setter on this field opens it to every role; without it the rule decides.
		with use_test_scripts(), patch.object(changed.meta.get_field("working_hours"), "allow_on_submit", 0):
			with patch("frappe.get_roles", return_value=["Payroll Operator"]):
				changed.validate_update_after_submit()
			with patch("frappe.get_roles", return_value=["HR User"]), self.assertRaises(frappe.UpdateAfterSubmitError):
				changed.validate_update_after_submit()

	def test_no_attendance_hook_pays_a_second_time(self):
		self.assertNotIn("Attendance", frappe.get_hooks("doc_events", app_name="one_fm"))
		self.assertIs(get_controller("Attendance"), AttendanceOverride)
