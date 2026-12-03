# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.operations.doctype.roster_client_day_off_checker.roster_client_day_off_checker import (
	CHECKER_PROCESS,
	generate_client_day_off_checker,
	get_take_action_data,
	start_checker_process,
)

MODULE = "one_fm.operations.doctype.roster_client_day_off_checker.roster_client_day_off_checker"


class StubChecker(frappe._dict):
	"""Stand-in for the checker document.

	A module-level class rather than a _dict carrying a lambda: Frappe pickles values it
	caches, and a locally defined lambda cannot be pickled.
	"""

	def check_permission(self, *args, **kwargs):
		return None


class TestRosterClientDayOffChecker(FrappeTestCase):
	pass


RULE_NAMES = (
	"Roster Client Day Off Checker - Site Supervisor",
	"Roster Client Day Off Checker - Project Manager",
)


class TestMoveAssignmentToProcessa(FrappeTestCase):
	"""The Processa map assigns the checker, so the two Assignment Rules go."""

	def _create_rule(self, name, field):
		frappe.get_doc(
			{
				"doctype": "Assignment Rule",
				"name": name,
				"document_type": "Roster Client Day Off Checker",
				"priority": 1,
				"disabled": 0,
				"description": "Test rule",
				"assign_condition": 'status in ("Pending", "Overdue")',
				"unassign_condition": 'status == "Cancelled"',
				"close_condition": 'status == "Completed"',
				"rule": "Based on Field",
				"field": field,
				"assignment_days": [
					{"day": day}
					for day in (
						"Sunday",
						"Monday",
						"Tuesday",
						"Wednesday",
						"Thursday",
						"Friday",
						"Saturday",
					)
				],
			}
		).insert(ignore_permissions=True)

	def _run_patch(self):
		from one_fm.patches.v15_0.move_roster_client_day_off_checker_assignment_to_processa import (
			execute,
		)

		execute()

	def test_patch_removes_both_assignment_rules(self):
		for name in RULE_NAMES:
			frappe.delete_doc("Assignment Rule", name, ignore_missing=True, ignore_permissions=True)
		self._create_rule(RULE_NAMES[0], "site_supervisor_user")
		self._create_rule(RULE_NAMES[1], "project_manager_user")
		for name in RULE_NAMES:
			self.assertTrue(frappe.db.exists("Assignment Rule", name))

		self._run_patch()

		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))
		self.assertFalse(
			frappe.db.exists("Assignment Rule", {"document_type": "Roster Client Day Off Checker"})
		)

	def test_patch_does_not_raise_when_rules_are_already_gone(self):
		for name in RULE_NAMES:
			frappe.delete_doc("Assignment Rule", name, ignore_missing=True, ignore_permissions=True)

		self._run_patch()
		self._run_patch()

		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))


class TestTakeActionData(FrappeTestCase):
	"""
	WI-001690: Take Action opens the roster pre-filtered by employee, project, site, shift
	and role. The checker document and Employee lookup are stubbed so the filter
	resolution is tested without Employee/Operations fixtures.
	"""

	def _checker(self, **overrides):
		doc = StubChecker(
			{
				"name": "OPR-RCDOC-TEST",
				"employee": "EMP-TEST-0001",
				"employee_id": "EMPID-1",
				"employee_name": "Test Worker",
				"project_allocation": "Project A",
				"site_allocation": "Site A",
				"shift_allocation": "Shift A",
				"date": "2026-07-11",
			}
		)
		doc.update(overrides)
		return doc

	def _employee(self, **overrides):
		employee = frappe._dict(
			{
				"project": "Employee Project",
				"site": "Employee Site",
				"shift": "Employee Shift",
				"custom_operations_role_allocation": "Role A",
				"employee_id": "EMPID-FALLBACK",
				"employee_name": "Fallback Name",
			}
		)
		employee.update(overrides)
		return employee

	def _run(self, checker=None, employee="default"):
		employee_value = self._employee() if employee == "default" else employee
		with patch(f"{MODULE}.frappe.get_doc", return_value=checker or self._checker()):
			with patch(f"{MODULE}.frappe.db.get_value", return_value=employee_value):
				return get_take_action_data("OPR-RCDOC-TEST")

	def test_every_filter_the_ac_asks_for_is_returned(self):
		params = self._run()["params"]

		# AC: Employee Name & ID, Project, Site, Shift, Role
		self.assertEqual(params["employee_id"], "EMPID-1")
		self.assertEqual(params["employee_name"], "Test Worker")
		self.assertEqual(params["project"], "Project A")
		self.assertEqual(params["site"], "Site A")
		self.assertEqual(params["shift"], "Shift A")
		self.assertEqual(params["operations_role"], "Role A")

	def test_redirects_to_the_roster(self):
		result = self._run()

		self.assertEqual(result["path"], "/app/roster")
		# These two open the right view; the rest are read by setup_staff_filters().
		self.assertEqual(result["params"]["main_view"], "roster")
		self.assertEqual(result["params"]["sub_view"], "roster")

	def test_calendar_opens_on_the_checker_month(self):
		params = self._run()["params"]

		self.assertEqual(params["year"], "2026")
		self.assertEqual(params["month"], "7")

	def test_allocations_fall_back_to_the_employee_record(self):
		# The checker stores allocations as free text and they can be blank. The Employee
		# record is the fallback, and is the only source for the operations role.
		checker = self._checker(project_allocation="", site_allocation=None, shift_allocation="")
		params = self._run(checker=checker)["params"]

		self.assertEqual(params["project"], "Employee Project")
		self.assertEqual(params["site"], "Employee Site")
		self.assertEqual(params["shift"], "Employee Shift")
		self.assertEqual(params["operations_role"], "Role A")

	def test_employee_identity_falls_back_too(self):
		checker = self._checker(employee_id="", employee_name="")
		params = self._run(checker=checker)["params"]

		self.assertEqual(params["employee_id"], "EMPID-FALLBACK")
		self.assertEqual(params["employee_name"], "Fallback Name")

	def test_missing_employee_record_does_not_raise(self):
		# get_value returns None when the Employee is gone. The button should still open
		# the roster with whatever the checker itself holds rather than erroring.
		params = self._run(employee=None)["params"]

		self.assertEqual(params["project"], "Project A")
		self.assertIsNone(params["operations_role"])

	def test_no_date_falls_back_to_today(self):
		checker = self._checker(date=None)
		params = self._run(checker=checker)["params"]

		today = frappe.utils.getdate(frappe.utils.nowdate())
		self.assertEqual(params["year"], str(today.year))
		self.assertEqual(params["month"], str(today.month))


class TestGenerateClientDayOffChecker(FrappeTestCase):
	"""The list view button starts the Processa map instead of running the old scheduled job."""

	def test_enqueues_the_start_with_the_active_model(self):
		with patch(f"{MODULE}.frappe.db.exists", return_value=True):
			with patch(f"{MODULE}.frappe.db.get_value", return_value="Model A") as get_value:
				with patch(f"{MODULE}.frappe.enqueue") as enqueue:
					generate_client_day_off_checker()

		get_value.assert_called_once_with(
			"BPMN Process Model", {"process_name": CHECKER_PROCESS, "is_active": 1}
		)
		enqueue.assert_called_once_with(
			start_checker_process, queue="long", timeout=4000, model_name="Model A"
		)

	def test_throws_when_the_process_is_not_active(self):
		# exists is patched too: it calls get_value, so the role check would fail first.
		with patch(f"{MODULE}.frappe.db.exists", return_value=True):
			with patch(f"{MODULE}.frappe.db.get_value", return_value=None):
				with patch(f"{MODULE}.frappe.enqueue") as enqueue:
					with self.assertRaises(frappe.ValidationError):
						generate_client_day_off_checker()

		enqueue.assert_not_called()

	def test_user_without_a_role_is_refused(self):
		with patch(f"{MODULE}.frappe.db.exists", return_value=None):
			with patch(f"{MODULE}.frappe.enqueue") as enqueue:
				with self.assertRaises(frappe.PermissionError):
					generate_client_day_off_checker()

		enqueue.assert_not_called()

	def test_only_a_post_request_can_start_the_run(self):
		self.assertEqual(
			frappe.allowed_http_methods_for_whitelisted_func[generate_client_day_off_checker], ["POST"]
		)


class TestStartCheckerProcess(FrappeTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")

	def test_starts_the_map_as_administrator(self):
		frappe.set_user("Guest")
		seen_user = []

		with patch(
			"processa.api.instances.start_process",
			side_effect=lambda *args, **kwargs: seen_user.append(frappe.session.user),
		) as start_process:
			start_checker_process("Some Model")

		start_process.assert_called_once_with("Some Model")
		self.assertEqual(seen_user, ["Administrator"])
		self.assertEqual(frappe.session.user, "Administrator")
