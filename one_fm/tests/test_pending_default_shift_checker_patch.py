import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, add_months, add_to_date, now_datetime, today

from one_fm.patches.v15_0.set_pending_default_shift_checker_workflow_state import execute


def make_checker(employee, start_date, end_date, minutes_ago, status="Pending"):
	checker = frappe.get_doc(
		{
			"doctype": "Default Shift Checker",
			"name": frappe.generate_hash(length=12),
			"employee": employee,
			"start_date": start_date,
			"end_date": end_date,
			"status": status,
			"creation": add_to_date(now_datetime(), minutes=-minutes_ago),
		}
	)
	checker.db_insert()
	return checker.name


class TestPendingDefaultShiftCheckerPatch(FrappeTestCase):
	def test_only_the_newest_record_per_employee_and_open_period_gets_pending(self):
		end = add_months(today(), 1)
		older = make_checker("PLM-EMP-A", today(), end, 20)
		newer = make_checker("PLM-EMP-A", add_days(today(), 1), end, 10)
		other = make_checker("PLM-EMP-B", today(), end, 10)
		ended = make_checker("PLM-EMP-C", add_days(today(), -40), add_days(today(), -1), 10)
		done = make_checker("PLM-EMP-D", today(), end, 10, status="Completed")
		old_of_started = make_checker("PLM-EMP-E", today(), end, 20)
		started = make_checker("PLM-EMP-E", add_days(today(), 1), end, 10)
		frappe.get_doc(
			{
				"doctype": "BPMN Process Instance",
				"name": frappe.generate_hash(length=10),
				"context_doctype": "Default Shift Checker",
				"context_docname": started,
			}
		).db_insert()
		execute()
		names = (older, newer, other, ended, done, old_of_started, started)
		states = {n: frappe.db.get_value("Default Shift Checker", n, "workflow_state") for n in names}
		self.assertEqual(
			states,
			{
				older: None,
				newer: "Pending",
				other: "Pending",
				ended: None,
				done: None,
				old_of_started: None,
				started: None,
			},
		)
