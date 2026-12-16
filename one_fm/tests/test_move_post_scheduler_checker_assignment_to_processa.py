import os

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.move_post_scheduler_checker_assignment_to_processa import execute
from one_fm.setup.assignment_rule import create_assignment_rules, delete_assignment_rules

CHECKER_DOCTYPE = "Post Scheduler Checker"
RULE_NAMES = (
	"Post Scheduler Checker - Project Manager",
	"Post Schedule Checker - Site Supervisor",
	"Post Schedule Checker - Project Manager",
)
OTHER_RULE = "Test Other Doctype Assignment Rule"
OTHER_DOCTYPE = "Roster Client Day Off Checker"
CHECKER_NAME = "TEST-PSC-ASSIGNMENT-MOVE"
DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")

SITE_SUPERVISOR_ROLE = "Site Supervisor"
PROJECT_MANAGER_ROLE = "Project Manager"
SITE_SUPERVISOR_USER = "test-psc-site-supervisor@example.com"
PROJECT_MANAGER_USER = "test-psc-project-manager@example.com"
NO_ROLE_USER = "test-psc-no-role@example.com"
RESTRICTED_USER = "test-psc-restricted-supervisor@example.com"
TEST_USERS = (SITE_SUPERVISOR_USER, PROJECT_MANAGER_USER, NO_ROLE_USER, RESTRICTED_USER)
OWN_EMPLOYEE = "TEST-PSC-EMP-OWN"
OTHER_EMPLOYEE = "TEST-PSC-EMP-OTHER"


class TestMovePostSchedulerCheckerAssignmentToProcessa(FrappeTestCase):
	def setUp(self):
		self.addCleanup(self.cleanup)
		self.cleanup()

	def cleanup(self):
		for name in (*RULE_NAMES, OTHER_RULE):
			frappe.delete_doc("Assignment Rule", name, ignore_missing=True)
		frappe.db.delete("ToDo", {"reference_type": CHECKER_DOCTYPE, "reference_name": CHECKER_NAME})
		frappe.db.delete("User Permission", {"user": ("in", TEST_USERS)})
		for user in TEST_USERS:
			frappe.delete_doc("User", user, ignore_missing=True, force=True)
		frappe.db.delete("Custom DocPerm", {"parent": CHECKER_DOCTYPE})
		frappe.clear_cache(doctype=CHECKER_DOCTYPE)

	def create_rule(self, name, document_type, field):
		frappe.get_doc(
			{
				"doctype": "Assignment Rule",
				"name": name,
				"document_type": document_type,
				"priority": 1,
				"disabled": 0,
				"description": "Test rule",
				"assign_condition": 'status in ("Pending", "Overdue")',
				"unassign_condition": 'status == "Cancelled"',
				"close_condition": 'status == "Completed"',
				"rule": "Based on Field",
				"field": field,
				"assignment_days": [{"day": day} for day in DAYS],
			}
		).insert()

	def create_checker_rules(self):
		self.create_rule(RULE_NAMES[0], CHECKER_DOCTYPE, "project_manager_user")
		self.create_rule(RULE_NAMES[1], CHECKER_DOCTYPE, "site_supervisor_user")
		self.create_rule(RULE_NAMES[2], CHECKER_DOCTYPE, "project_manager_user")

	def test_patch_removes_all_three_assignment_rules(self):
		self.create_checker_rules()
		for name in RULE_NAMES:
			self.assertTrue(frappe.db.exists("Assignment Rule", name))

		execute()

		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))

	def test_patch_does_not_raise_when_rules_are_already_gone(self):
		execute()
		execute()

		self.create_checker_rules()
		execute()
		execute()

		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))

	def test_open_todo_on_checker_stays_open(self):
		self.create_checker_rules()
		todo = frappe.get_doc(
			{
				"doctype": "ToDo",
				"allocated_to": "Administrator",
				"reference_type": CHECKER_DOCTYPE,
				"reference_name": CHECKER_NAME,
				"description": "Test checker assignment",
				"status": "Open",
			}
		)
		# No real checker is created, so insert() would fail on the reference. Write the row directly.
		todo.name = frappe.generate_hash(length=10)
		todo.set_user_and_timestamp()
		todo.db_insert()

		execute()

		self.assertFalse(frappe.db.exists("Assignment Rule", RULE_NAMES[0]))
		self.assertTrue(frappe.db.exists("ToDo", todo.name))
		self.assertEqual(frappe.db.get_value("ToDo", todo.name, "status"), "Open")

	def test_patch_keeps_other_assignment_rules(self):
		self.create_checker_rules()
		self.create_rule(OTHER_RULE, OTHER_DOCTYPE, "site_supervisor_user")

		execute()

		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))
		self.assertTrue(frappe.db.exists("Assignment Rule", OTHER_RULE))

	def test_rule_file_is_no_longer_shipped(self):
		folder = frappe.get_app_path("one_fm", "custom", "assignment_rule")
		shipped = [
			file_name for file_name in os.listdir(folder) if file_name.startswith("post_schedule_checker_")
		]
		self.assertEqual(shipped, [])

	def test_assignment_rule_setup_still_runs(self):
		create_assignment_rules()
		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))

		delete_assignment_rules()
		for name in RULE_NAMES:
			self.assertFalse(frappe.db.exists("Assignment Rule", name))

	def start_from_site_with_custom_docperm(self):
		"""Sites already hold Custom DocPerm rows, which replace the DocType JSON permissions."""
		frappe.db.delete("Custom DocPerm", {"parent": CHECKER_DOCTYPE})
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": CHECKER_DOCTYPE,
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": "System Manager",
				"permlevel": 0,
				"read": 1,
				"write": 1,
				"create": 1,
				"delete": 1,
			}
		).insert()
		frappe.clear_cache(doctype=CHECKER_DOCTYPE)

	def create_user(self, email, roles):
		for role in roles:
			if not frappe.db.exists("Role", role):
				frappe.get_doc({"doctype": "Role", "role_name": role}).insert()
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "Test",
				"send_welcome_email": 0,
				"roles": [{"role": role} for role in roles],
			}
		).insert()

	def create_users(self):
		self.create_user(SITE_SUPERVISOR_USER, [SITE_SUPERVISOR_ROLE])
		self.create_user(PROJECT_MANAGER_USER, [PROJECT_MANAGER_ROLE])
		self.create_user(NO_ROLE_USER, [])

	def has_permission(self, ptype, user, doc=None):
		frappe.clear_cache(user=user)
		return frappe.has_permission(CHECKER_DOCTYPE, ptype=ptype, doc=doc, user=user)

	def test_before_patch_the_two_roles_cannot_write(self):
		self.start_from_site_with_custom_docperm()
		self.create_users()

		self.assertFalse(self.has_permission("write", SITE_SUPERVISOR_USER))
		self.assertFalse(self.has_permission("write", PROJECT_MANAGER_USER))

	def test_patch_gives_write_to_site_supervisor_and_project_manager_only(self):
		self.start_from_site_with_custom_docperm()
		self.create_users()

		execute()

		self.assertTrue(self.has_permission("read", SITE_SUPERVISOR_USER))
		self.assertTrue(self.has_permission("write", SITE_SUPERVISOR_USER))
		self.assertTrue(self.has_permission("read", PROJECT_MANAGER_USER))
		self.assertTrue(self.has_permission("write", PROJECT_MANAGER_USER))
		self.assertFalse(self.has_permission("write", NO_ROLE_USER))

	def test_patch_does_not_give_create_or_delete(self):
		self.start_from_site_with_custom_docperm()
		self.create_users()

		execute()
		execute()

		for user in (SITE_SUPERVISOR_USER, PROJECT_MANAGER_USER):
			self.assertFalse(self.has_permission("create", user))
			self.assertFalse(self.has_permission("delete", user))

		for role in (SITE_SUPERVISOR_ROLE, PROJECT_MANAGER_ROLE):
			row = frappe.db.get_value(
				"Custom DocPerm",
				{"parent": CHECKER_DOCTYPE, "role": role, "permlevel": 0},
				["read", "write", "create", "delete"],
				as_dict=True,
			)
			self.assertEqual((row.read, row.write, row.create, row.delete), (1, 1, 0, 0))

	def test_patch_keeps_system_manager_permissions(self):
		self.start_from_site_with_custom_docperm()

		execute()

		row = frappe.db.get_value(
			"Custom DocPerm",
			{"parent": CHECKER_DOCTYPE, "role": "System Manager", "permlevel": 0},
			["write", "create", "delete"],
			as_dict=True,
		)
		self.assertEqual((row.write, row.create, row.delete), (1, 1, 1))

	def test_site_supervisor_limited_to_own_employee_can_write_other_managers_checker(self):
		self.start_from_site_with_custom_docperm()
		self.create_user(RESTRICTED_USER, [SITE_SUPERVISOR_ROLE])
		user_permission = frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": RESTRICTED_USER,
				"allow": "Employee",
				"for_value": OWN_EMPLOYEE,
				"apply_to_all_doctypes": 1,
			}
		)
		# No real employee is created, so insert() would fail on the link. Write the row directly.
		user_permission.name = frappe.generate_hash(length=10)
		user_permission.set_user_and_timestamp()
		user_permission.db_insert()

		execute()

		checker = frappe.get_doc(
			{
				"doctype": CHECKER_DOCTYPE,
				"name": CHECKER_NAME,
				"site_supervisor": OWN_EMPLOYEE,
				"project_manager": OTHER_EMPLOYEE,
			}
		)
		self.assertTrue(self.has_permission("write", RESTRICTED_USER, doc=checker))
