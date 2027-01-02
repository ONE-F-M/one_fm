import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm import project_custom
from one_fm.one_fm import utils as one_fm_utils
from one_fm.one_fm.doctype.employee_resignation.test_employee_resignation_api import (
	_make_employee,
	_make_user,
)
from one_fm.one_fm.page.ows import ows
from one_fm.one_fm.page.roster import roster
from one_fm.operations.doctype.employee_schedule import employee_schedule
from one_fm.operations.doctype.operations_role import operations_role
from one_fm.operations.doctype.operations_site import operations_site
from one_fm.overrides import attendance, shift_request
from one_fm.tests.test_check_in_processa_scripts import broken, save_rules

INJECTION = 'x" OR 1=1 -- '
LINK_ARGS = ("Operations Role", "", "name", 0, 20)


class TestRosterLookupAccess(FrappeTestCase):
	def setUp(self):
		self.employee_user = _make_user("test-own-lookup-employee@example.com", "Lookup Employee")
		self.supervisor = _make_user("test-own-lookup-supervisor@example.com", "Lookup Supervisor")
		self.outsider = _make_user("test-own-lookup-outsider@example.com", "Lookup Outsider")
		frappe.get_doc("User", self.employee_user).add_roles("Employee")
		frappe.get_doc("User", self.supervisor).add_roles("Site Supervisor", "Employee")

	def assert_refused(self, user, method, *args, **kwargs):
		with self.set_user(user), self.assertRaises(frappe.PermissionError):
			method(*args, **kwargs)

	def test_link_lookups_refuse_users_without_access(self):
		self.assert_refused(self.outsider, roster.get_filtered_operations_role, *LINK_ARGS, {"shift": "S"})
		self.assert_refused(self.outsider, shift_request.get_operations_role, *LINK_ARGS, {"operations_shift": "S"})
		self.assert_refused(self.outsider, shift_request.get_employees, "Employee", "", "name", 0, 20, {})
		self.assert_refused(self.employee_user, employee_schedule.get_operations_posts, *LINK_ARGS, {"shift": "S"})

	def test_link_lookups_treat_the_shift_as_a_value(self):
		calls = (
			(roster.get_filtered_operations_role, "shift"),
			(shift_request.get_operations_role, "operations_shift"),
			(employee_schedule.get_operations_posts, "shift"),
		)
		for method, key in calls:
			with self.subTest(method=method.__name__):
				self.assertFalse(method(*LINK_ARGS, {key: INJECTION}))
				self.assertFalse(method(*LINK_ARGS, {key: ["like", "%"]}))
				self.assertFalse(method(*LINK_ARGS, {}))

	def test_role_lookup_returns_the_active_roles_of_the_shift(self):
		shift = frappe.db.get_value("Operations Role", {"status": "Active", "shift": ["is", "set"]}, "shift")
		if not shift:
			self.skipTest("needs an Operations Role on the site")
		expected = set(frappe.get_all("Operations Role", {"status": "Active", "shift": shift}, pluck="name"))
		with self.set_user(self.supervisor):
			rows = roster.get_filtered_operations_role(*LINK_ARGS, {"shift": shift})
		self.assertEqual({row[0] for row in rows}, expected)

	def test_employee_search_returns_only_the_user_and_managed_staff(self):
		own = _make_employee("LookupOwn", self.employee_user)
		report = _make_employee("LookupReport", self.supervisor)
		frappe.db.set_value("Employee", report, "reports_to", own)
		with self.set_user(self.employee_user):
			self.assertEqual({row[0] for row in self.search("")}, {own, report})
			self.assertEqual({row[0] for row in self.search(report)}, {report})
			self.assertFalse(self.search("x%') UNION SELECT name, name, name FROM tabUser -- "))

	def test_employee_search_for_hr_returns_active_employees_only(self):
		hr_user = _make_user("test-own-lookup-hr@example.com", "Lookup HR")
		frappe.get_doc("User", hr_user).add_roles("HR User", "Employee")
		active = _make_employee("LookupActive", self.employee_user)
		left = _make_employee("LookupLeft", _make_user("test-own-lookup-left@example.com", "Lookup Left"))
		frappe.db.set_value("Employee", left, "status", "Left")
		with self.set_user(hr_user):
			self.assertEqual({row[0] for row in self.search(active)}, {active})
			self.assertFalse(self.search(left))

	def search(self, txt):
		return shift_request.get_employees("Employee", txt, "name", 0, 20, {})

	def test_roster_pages_need_access_to_employee_schedule(self):
		for method, args in (
			(roster.get_roster_view, ("2030-01-01", "2030-01-02")),
			(roster.get_event_locations, ()),
			(roster.search_staff, ("employee_id", "1")),
			(roster.get_employee_detail, ("X",)),
			(roster.get_employee_details, ("X",)),
			(roster.get_relievers_query, ("Employee", "", "name", 0, 20, {})),
		):
			with self.subTest(method=method.__name__):
				self.assert_refused(self.employee_user, method, *args)

	def test_scheduling_actions_need_a_roster_role(self):
		cells = json.dumps([{"employee": "X", "date": "2030-01-01"}])
		with patch.object(roster, "run_roster_action") as action:
			self.assert_refused(self.employee_user, roster.schedule_overtime, cells, "S", "R", "2030-01-01")
			self.assert_refused(self.employee_user, roster.schedule_staff, cells, "S", "R", "false", "2030-01-01", None)
			self.assert_refused(self.employee_user, roster.unschedule_staff, cells, "Basic")
			self.assert_refused(self.employee_user, roster.dayoff, cells)
			self.assert_refused(self.employee_user, roster.suspend_employee_action, cells)
		action.assert_not_called()

	def test_post_schedule_rows_are_escaped(self):
		row = roster.get_escaped_row('a"b', "c'd", None, "50%")
		self.assertEqual(frappe.db.sql(f"select * from (values {row}) t")[0], ('a"b', "c'd", "", "50%"))

	def test_deleting_future_schedules_needs_write_on_the_parent_record(self):
		with patch.object(frappe.db, "delete") as delete:
			for method, args, doctype in (
				(one_fm_utils.delete_linked_schedules, ("Operations Site",), "Operations Site"),
				(one_fm_utils.delete_linked_schedules, ("Operations Shift",), "Operations Shift"),
				(project_custom.delete_future_schedules, (), "Project"),
				(operations_role.delete_future_schedules, (), "Operations Role"),
			):
				name = frappe.db.get_value(doctype, {})
				if not name:
					self.skipTest(f"needs a {doctype} on the site")
				with self.subTest(doctype=doctype):
					delete.reset_mock()
					self.assert_refused(self.employee_user, method, *args, name)
					delete.assert_not_called()
					method(*args, name)
					self.assertEqual(delete.call_args.args[0], "Employee Schedule")
					self.assertIn(name, delete.call_args.args[1].values())

	def test_site_changes_need_write_and_revert_only_real_fields(self):
		site = frappe.db.get_value("Operations Site", {})
		if not site:
			self.skipTest("needs an Operations Site on the site")
		change = frappe.get_doc({
			"doctype": "Operations Changes", "parent": site, "parenttype": "Operations Site", "parentfield": "changes_log",
			"diff": json.dumps([["site_name", 'Old "name"', "New"], ['x`="1", `owner', "bad", ""]]),
		})
		change.db_insert()
		self.assert_refused(self.employee_user, operations_site.changes_action, "Rejected", site, change.name)
		operations_site.changes_action("Rejected", site, 'x") OR ("1"="1')
		self.assertTrue(frappe.db.exists("Operations Changes", change.name))
		operations_site.changes_action("Rejected", site, f"{change.name},")
		self.assertEqual(frappe.db.get_value("Operations Site", site, "site_name"), 'Old "name"')
		self.assertFalse(frappe.db.exists("Operations Changes", change.name))

	def test_marking_attendance_needs_permission(self):
		with patch.object(attendance, "mark_single_attendance") as mark, patch.object(attendance, "mark_for_shift_assignment"):
			self.assert_refused(self.employee_user, attendance.mark_bulk_attendance, "X", "2030-01-01", "2030-01-01")
			mark.assert_not_called()
			attendance.mark_bulk_attendance("X", "2030-01-01", "2030-01-02")
			self.assertEqual(mark.call_count, 2)
		self.assertNotIn(attendance.mark_single_attendance, frappe.whitelisted)

	def test_duplicate_checkin_is_found_and_unexpected_errors_hide_the_traceback(self):
		employee = _make_employee("LookupCheckin", self.employee_user)
		first = frappe.get_doc({
			"doctype": "Employee Checkin", "name": "TEST-LOOKUP-CHECKIN", "employee": employee,
			"shift_assignment": "SA-TEST", "time": "2030-01-01 08:00:00",
		})
		first.db_insert()
		second = frappe.get_doc({
			"doctype": "Employee Checkin", "employee": employee, "shift_assignment": "SA-TEST", "time": "2030-01-01 08:00:00",
		})
		with save_rules() as rules:
			self.assertRaises(frappe.ValidationError, rules["block_duplicate_log"], second)
			second.shift_assignment = "SA' OR '1'='1"
			rules["block_duplicate_log"](second)
		with save_rules(validate=broken):
			with self.assertRaises(frappe.ValidationError) as error:
				second.validate()
		self.assertNotIn("secret detail", str(error.exception))
		self.assertNotIn("Traceback", str(error.exception))

	def test_ows_filters_are_values(self):
		self.assertEqual(ows.get_todo_filters({"name": "a' OR 1=1", "x = 1 OR name": "y"}), [["name", "like", "%a' OR 1=1%"]])
		with self.set_user(self.employee_user):
			data = ows.get_defaults(json.dumps([{"priority": "' OR 1=1 -- "}, {}]), 1, 0)
			self.assertEqual(data.my_todos, [])
			ows.get_okr_details("2026' OR '1'='1", "Q1")
