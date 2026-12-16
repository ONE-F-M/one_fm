# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script that creates the daily Client Day Off checkers in the Processa map.

The script lives on the site and moves between sites with the process export, so its body is
mirrored here. test_site_script_matches_this_file catches a site copy that has drifted.
"""

from datetime import date
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

SCRIPT_NAME = "Create Roster Client Day Off Checkers"
SCRIPT = """# One Pending checker per shift-working employee with more than one counted Client Day Off in this week and the next (Sunday to Saturday).
# A Client Day Off is not counted when the employee's own post (shift + operations role) is Client Post Off that date
# and the employees on Client Day Off do not outnumber the Client Post Off posts. If they do, the day counts for all of them.
# An employee with no shift or no operations role has every Client Day Off counted.
from one_fm.operations.doctype.operations_shift.operations_shift import get_shift_supervisor

today = frappe.utils.getdate(frappe.utils.nowdate())
week_start = frappe.utils.add_days(today, -(today.isoweekday() % 7))
window_end = frappe.utils.add_days(week_start, 13)
this_year, this_week, _weekday = frappe.utils.add_days(week_start, 1).isocalendar()
next_year, next_week, _weekday = frappe.utils.add_days(week_start, 8).isocalendar()
reporting_week = f"Week {this_week}-{next_week} {this_year}" + ("" if this_year == next_year else f"/{next_year}")

days_off = {}
for row in frappe.get_all(
    "Employee Schedule",
    filters={"date": ["between", [week_start, window_end]], "employee_availability": "Client Day Off"},
    fields=["employee", "date"],
):
    days_off.setdefault(row.employee, []).append(frappe.utils.getdate(row.date))

employees = [
    employee
    for employee in frappe.get_all(
        "Employee",
        filters={"name": ["in", list(days_off)], "status": ["in", ["Active", "Vacation"]], "shift_working": 1},
        fields=["name", "shift", "site", "project", "relieving_date", "custom_operations_role_allocation as role"],
    )
    if not employee.relieving_date or employee.relieving_date > today
]

closed_posts = {
    (row.shift, row.operations_role, frappe.utils.getdate(row.date)): row.total
    for row in frappe.get_all(
        "Post Schedule",
        filters={"date": ["between", [week_start, window_end]], "post_status": "Client Post Off"},
        fields=["shift", "operations_role", "date", "count(name) as total"],
        group_by="shift, operations_role, date",
    )
}
headcount = {}
for employee in employees:
    if employee.shift and employee.role:
        for day in set(days_off[employee.name]):
            post_day = (employee.shift, employee.role, day)
            headcount[post_day] = headcount.get(post_day, 0) + 1

counts = {}
for employee in employees:
    counted = 0
    for day in days_off[employee.name]:
        post_day = (employee.shift, employee.role, day)
        # headcount holds only employees with a shift and a role.
        if post_day in headcount and headcount[post_day] <= closed_posts.get(post_day, 0):
            continue
        counted += 1
    counts[employee.name] = counted

shift_supervisors, site_supervisors, project_managers = {}, {}, {}
created, failed = 0, []
for employee in employees:
    if counts[employee.name] <= 1:
        continue
    frappe.db.savepoint("client_day_off_checker")
    try:
        latest = frappe.get_all(
            "Roster Client Day Off Checker",
            filters={"employee": employee.name, "monthweek": reporting_week},
            fields=["name", "status", "repeat_count"],
            order_by="creation desc",
            limit=1,
        )
        repeat_count = 1
        if latest and latest[0].status == "Pending":
            yesterday_count = frappe.db.get_value(
                "Roster Client Day Off Checker",
                {"employee": employee.name, "monthweek": reporting_week, "date": frappe.utils.add_days(today, -1)},
                "repeat_count",
            )
            repeat_count = (yesterday_count or latest[0].repeat_count) + 1
            frappe.delete_doc("Roster Client Day Off Checker", latest[0].name)
        elif latest and latest[0].status != "Completed":
            continue

        if employee.shift and employee.shift not in shift_supervisors:
            shift_supervisors[employee.shift] = get_shift_supervisor(employee.shift, today)
        if employee.site and employee.site not in site_supervisors:
            site_supervisors[employee.site] = frappe.db.get_value("Operations Site", employee.site, "site_supervisor")
        if employee.project and employee.project not in project_managers:
            project_managers[employee.project] = frappe.db.get_value("Project", employee.project, "project_manager")

        frappe.get_doc(
            {
                "doctype": "Roster Client Day Off Checker",
                "date": today,
                "monthweek": reporting_week,
                "status": "Pending",
                "repeat_count": repeat_count,
                "employee": employee.name,
                "assigned_client_day_off_count": counts[employee.name],
                "client_day_off_explanation": "The employee has been scheduled for more than 1 Client Day Off within the current and next week window. Client Day Offs on the post's Client Post Off days are excluded.",
                "shift_supervisor": shift_supervisors.get(employee.shift),
                "site_supervisor": site_supervisors.get(employee.site),
                "project_manager": project_managers.get(employee.project),
            }
        ).insert()
        created += 1
    except Exception as error:
        frappe.db.rollback(save_point="client_day_off_checker")
        failed.append({"employee": employee.name, "error": str(error)})

result["reporting_week"] = reporting_week
result["created"] = created
result["failed"] = failed
result["failed_count"] = len(failed)
"""

SUPERVISOR = "one_fm.operations.doctype.operations_shift.operations_shift.get_shift_supervisor"
CHECKER = "Roster Client Day Off Checker"
SHIFT = "Shift A"
ROLE = "Tea Boy"
# Today is Wed 9 Dec 2026, so the window is Sun 6 Dec - Sat 19 Dec 2026.
TODAY = "2026-12-09"
SAT_12 = date(2026, 12, 12)
SUN_13 = date(2026, 12, 13)
MON_14 = date(2026, 12, 14)
FRI_18 = date(2026, 12, 18)
SAT_19 = date(2026, 12, 19)


def make_employee(name, shift=SHIFT, role=ROLE, relieving_date=None):
	return frappe._dict(name=name, shift=shift, role=role, site=None, project=None, relieving_date=relieving_date)


def run(employees, days_off, closed_posts=None, latest=None, fail_for=None):
	"""Run the script on stubbed rows; return its result, the checkers it inserted and the delete mock."""
	rows = {
		"Employee Schedule": [frappe._dict(employee=name, date=day) for name, days in days_off.items() for day in days],
		"Employee": employees,
		"Post Schedule": [
			frappe._dict(shift=shift, operations_role=role, date=day, total=total)
			for (shift, role, day), total in (closed_posts or {}).items()
		],
		CHECKER: latest or [],
	}
	inserted = []

	def get_doc(values):
		checker = MagicMock()
		checker.insert.side_effect = lambda: inserted.append(values)
		if values["employee"] == fail_for:
			checker.insert.side_effect = ValueError("boom")
		return checker

	result = {}
	namespace = {"frappe": frappe, "doc": None, "task_data": {}, "result": result}
	with patch("frappe.utils.nowdate", return_value=TODAY), patch(SUPERVISOR, return_value=None), patch(
		"frappe.get_all", side_effect=lambda doctype, **kwargs: rows[doctype]
	) as get_all, patch("frappe.get_doc", side_effect=get_doc), patch("frappe.delete_doc") as delete, patch(
		"frappe.db", MagicMock(**{"get_value.return_value": None})
	):
		exec(SCRIPT, namespace)
	result["filters"] = {call.args[0]: call.kwargs["filters"] for call in get_all.call_args_list}
	return result, inserted, delete


def counts(inserted):
	return {values["employee"]: values["assigned_client_day_off_count"] for values in inserted}


class TestSiteScript(FrappeTestCase):
	def test_site_script_matches_this_file(self):
		saved = frappe.db.get_value("Server Script", SCRIPT_NAME, "script")
		if saved is not None:
			self.assertEqual(saved.strip(), SCRIPT.strip())


class TestClientPostOffExclusion(FrappeTestCase):
	"""A Client Day Off on a day the employee's own post is Client Post Off is not counted."""

	def test_no_checker_when_both_days_are_client_post_off(self):
		closed = {(SHIFT, ROLE, SAT_12): 1, (SHIFT, ROLE, SAT_19): 1}
		_result, inserted, _delete = run([make_employee("EMP-1")], {"EMP-1": [SAT_12, SAT_19]}, closed)
		self.assertEqual(inserted, [])

	def test_two_days_on_open_posts_raise_a_checker(self):
		result, inserted, _delete = run([make_employee("EMP-1")], {"EMP-1": [SUN_13, MON_14]})
		self.assertEqual(counts(inserted), {"EMP-1": 2})
		self.assertEqual(inserted[0]["monthweek"], "Week 50-51 2026")
		self.assertEqual(result["created"], 1)
		window = ["between", [date(2026, 12, 6), date(2026, 12, 19)]]
		self.assertEqual(result["filters"]["Employee Schedule"]["date"], window)
		self.assertEqual(result["filters"]["Post Schedule"], {"date": window, "post_status": "Client Post Off"})

	def test_client_post_off_days_do_not_count_toward_the_limit(self):
		closed = {(SHIFT, ROLE, SAT_12): 1, (SHIFT, ROLE, SAT_19): 1}
		_result, inserted, _delete = run([make_employee("EMP-1")], {"EMP-1": [SAT_12, SAT_19, SUN_13]}, closed)
		self.assertEqual(inserted, [])

	def test_the_checker_stores_the_counted_days_only(self):
		_result, inserted, _delete = run(
			[make_employee("EMP-1")], {"EMP-1": [SAT_12, SUN_13, MON_14]}, {(SHIFT, ROLE, SAT_12): 1}
		)
		self.assertEqual(counts(inserted), {"EMP-1": 2})

	def test_day_not_counted_when_people_off_do_not_exceed_closed_posts(self):
		employees = [make_employee(f"EMP-{i}") for i in range(3)]
		days_off = {e.name: [FRI_18, SUN_13] for e in employees}
		_result, inserted, _delete = run(employees, days_off, {(SHIFT, ROLE, FRI_18): 3})
		self.assertEqual(inserted, [])

	def test_day_counts_for_everyone_when_people_off_exceed_closed_posts(self):
		employees = [make_employee(f"EMP-{i}") for i in range(4)]
		days_off = {e.name: [FRI_18, SUN_13] for e in employees}
		_result, inserted, _delete = run(employees, days_off, {(SHIFT, ROLE, FRI_18): 3})
		self.assertEqual(counts(inserted), {f"EMP-{i}": 2 for i in range(4)})

	def test_other_shifts_and_roles_do_not_share_the_exclusion(self):
		closed = {("Other Shift", ROLE, SAT_12): 1, (SHIFT, "Other Role", SAT_19): 1}
		_result, inserted, _delete = run([make_employee("EMP-1")], {"EMP-1": [SAT_12, SAT_19]}, closed)
		self.assertEqual(counts(inserted), {"EMP-1": 2})

	def test_employee_without_shift_or_role_has_every_day_counted(self):
		employees = [make_employee("NO-SHIFT", shift=None), make_employee("NO-ROLE", role=None)]
		closed = {(None, ROLE, SAT_12): 1, (SHIFT, None, SAT_12): 1}
		_result, inserted, _delete = run(
			employees, {"NO-SHIFT": [SAT_12, SAT_19], "NO-ROLE": [SAT_12, SAT_19]}, closed
		)
		self.assertEqual(counts(inserted), {"NO-SHIFT": 2, "NO-ROLE": 2})

	def test_a_relieved_employee_is_skipped_and_not_in_the_headcount(self):
		employees = [make_employee("LEFT", relieving_date=date(2026, 12, 9)), make_employee("EMP-1")]
		days_off = {"LEFT": [SAT_12, SUN_13], "EMP-1": [SAT_12, SUN_13]}
		_result, inserted, _delete = run(employees, days_off, {(SHIFT, ROLE, SAT_12): 1})
		self.assertEqual(inserted, [])


class TestRepeatAndFailure(FrappeTestCase):
	def _latest(self, status):
		return [frappe._dict(name="OPR-RCDOC-EMP-1-Week 50-51 2026", status=status, repeat_count=2)]

	def test_pending_checker_is_replaced_with_repeat_plus_1(self):
		_result, inserted, delete = run([make_employee("EMP-1")], {"EMP-1": [SUN_13, MON_14]}, latest=self._latest("Pending"))
		delete.assert_called_once()
		self.assertEqual(inserted[0]["repeat_count"], 3)

	def test_pending_checker_is_left_alone_when_only_1_day_counts(self):
		_result, inserted, delete = run(
			[make_employee("EMP-1")], {"EMP-1": [SAT_12, MON_14]}, {(SHIFT, ROLE, SAT_12): 1}, self._latest("Pending")
		)
		delete.assert_not_called()
		self.assertEqual(inserted, [])

	def test_completed_checker_starts_again_at_1(self):
		_result, inserted, delete = run([make_employee("EMP-1")], {"EMP-1": [SUN_13, MON_14]}, latest=self._latest("Completed"))
		delete.assert_not_called()
		self.assertEqual(inserted[0]["repeat_count"], 1)

	def test_one_failed_employee_does_not_stop_the_rest(self):
		employees = [make_employee("EMP-BAD"), make_employee("EMP-GOOD")]
		days_off = {"EMP-BAD": [SUN_13, MON_14], "EMP-GOOD": [SUN_13, MON_14]}
		result, inserted, _delete = run(employees, days_off, fail_for="EMP-BAD")
		self.assertEqual(counts(inserted), {"EMP-GOOD": 2})
		self.assertEqual(result["failed"], [{"employee": "EMP-BAD", "error": "boom"}])
		self.assertEqual(result["failed_count"], 1)
