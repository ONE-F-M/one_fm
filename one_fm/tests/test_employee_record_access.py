# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides.attendance_request import get_permission_query_conditions as attendance_request_wrapper
from one_fm.permissions import (
	EMPLOYEE_RECORD_APPROVER_FIELDS,
	clear_employee_record_access_cache,
	get_permission_query_conditions,
	get_visible_employees,
	has_full_access,
	has_permission,
)

DOCTYPES = ("Leave Application", "Attendance Request", "Shift Permission")
PREFIX = "WI5808"
ACCESS_ROLE = "WI5808 Document Access"


def email(key):
	return "wi5808_{0}@example.com".format(key)


def insert_raw(doctype, name, **values):
	"""Insert a row without running controller validation (these tests only need the columns)."""
	doc = frappe.get_doc({"doctype": doctype, "name": name, "docstatus": 0, **values})
	now = frappe.utils.now()
	doc.owner = doc.modified_by = "Administrator"
	doc.creation = doc.modified = now
	doc.db_insert()
	return doc


def create_employee(first_name, user_email, reports_to=None):
	"""Same factory idea as overrides/test_attendance_request_permission.py: a User plus a linked
	Employee. The Employee row is inserted raw because the controller's validate() depends on
	HR custom fields that this test does not need."""
	if not frappe.db.exists("User", user_email):
		frappe.get_doc({
			"doctype": "User", "email": user_email, "first_name": first_name,
			"send_welcome_email": 0, "roles": [{"doctype": "Has Role", "role": "Employee"}],
		}).insert(ignore_permissions=True)
	name = "{0}-EMP-{1}".format(PREFIX, first_name.replace(" ", "-"))
	insert_raw(
		"Employee", name, employee_name=first_name, first_name=first_name, user_id=user_email,
		reports_to=reports_to, status="Active",
	)
	return name


def create_record(doctype, key, employee, **values):
	name = "{0}-{1}-{2}".format(PREFIX, doctype.split()[0][:2].upper(), key)
	insert_raw(doctype, name, employee=employee, **values)
	return name


def visible_names(user, doctype):
	"""Names of the test records of this doctype that the list condition lets the user see."""
	condition = get_permission_query_conditions(user, doctype)
	query = "select name from `tab" + doctype + "` where name like 'WI5808-%'"
	if condition:
		query += " and " + condition
	return {row[0] for row in frappe.db.sql(query)}


class TestEmployeeRecordAccess(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		clear_employee_record_access_cache()

		cls.boss = create_employee("WI5808 Boss", email("boss"))
		cls.manager = create_employee("WI5808 Manager", email("manager"), reports_to=cls.boss)
		cls.emp_a = create_employee("WI5808 A", email("a"), reports_to=cls.manager)
		cls.emp_b = create_employee("WI5808 B", email("b"), reports_to=cls.manager)
		cls.stranger = create_employee("WI5808 Stranger", email("stranger"))
		cls.site_sup = create_employee("WI5808 Site Sup", email("site_sup"))
		cls.shift_sup = create_employee("WI5808 Shift Sup", email("shift_sup"))
		cls.old_shift_sup = create_employee("WI5808 Old Shift Sup", email("old_shift_sup"))
		cls.proj_mgr = create_employee("WI5808 Proj Mgr", email("proj_mgr"))
		cls.approver = create_employee("WI5808 Approver", email("approver"))
		cls.assignee = create_employee("WI5808 Assignee", email("assignee"))
		cls.on_site = create_employee("WI5808 On Site", email("on_site"))
		cls.on_shift = create_employee("WI5808 On Shift", email("on_shift"))
		cls.on_old_shift = create_employee("WI5808 On Old Shift", email("on_old_shift"))
		cls.on_project = create_employee("WI5808 On Project", email("on_project"))

		# Operations hierarchy, inserted raw so no unrelated mandatory fields get in the way
		insert_raw("Operations Site", PREFIX + "-SITE", site_supervisor=cls.site_sup)
		insert_raw("Operations Shift", PREFIX + "-SHIFT", status="Active")
		insert_raw("Operations Shift", PREFIX + "-OLD-SHIFT", status="Inactive")
		for parent, supervisor in (
			(PREFIX + "-SHIFT", cls.shift_sup),
			(PREFIX + "-OLD-SHIFT", cls.old_shift_sup),
		):
			insert_raw(
				"Operations Shift Supervisor", "{0}-{1}".format(parent, supervisor),
				parent=parent, parenttype="Operations Shift", parentfield="shift_supervisor",
				supervisor=supervisor,
			)
		insert_raw("Project", PREFIX + "-PROJECT", project_manager=cls.proj_mgr)

		for employee, field, value in (
			(cls.on_site, "site", PREFIX + "-SITE"),
			(cls.on_shift, "shift", PREFIX + "-SHIFT"),
			(cls.on_old_shift, "shift", PREFIX + "-OLD-SHIFT"),
			(cls.on_project, "project", PREFIX + "-PROJECT"),
		):
			frappe.db.set_value("Employee", employee, field, value, update_modified=False)

		cls.approver_user = email("approver")
		cls.assignee_user = email("assignee")

		# One record per employee per doctype; approver fields are set where a doctype has them
		cls.records = {}
		for doctype in DOCTYPES:
			rec = {}
			for key, employee in (
				("a", cls.emp_a), ("b", cls.emp_b), ("manager", cls.manager), ("boss", cls.boss),
				("stranger", cls.stranger), ("on_site", cls.on_site), ("on_shift", cls.on_shift),
				("on_old_shift", cls.on_old_shift), ("on_project", cls.on_project),
			):
				rec[key] = create_record(doctype, key, employee)

			# Owned by an unrelated employee but naming the approver / handler
			fields = EMPLOYEE_RECORD_APPROVER_FIELDS[doctype]
			named = {f: cls.approver for f in fields["employee"]}
			named.update({f: cls.approver_user for f in fields["user"]})
			rec["named"] = create_record(doctype, "named", cls.stranger, **named)

			# Owned by an unrelated employee but assigned to a user
			rec["assigned"] = create_record(doctype, "assigned", cls.stranger)
			frappe.db.set_value(
				doctype, rec["assigned"], "_assign", json.dumps([cls.assignee_user]), update_modified=False
			)
			cls.records[doctype] = rec

		# A role that stands in for a Document Access Role
		if not frappe.db.exists("Role", ACCESS_ROLE):
			frappe.get_doc({"doctype": "Role", "role_name": ACCESS_ROLE}).insert(ignore_permissions=True)
		insert_raw(
			"ONEFM Document Access Roles Detail", PREFIX + "-ACCESS-ROLE",
			parent="ONEFM General Setting", parenttype="ONEFM General Setting",
			parentfield="document_access_roles", role=ACCESS_ROLE,
		)

		if not frappe.db.exists("User", email("no_employee")):
			frappe.get_doc({
				"doctype": "User", "email": email("no_employee"), "first_name": "WI5808 No Employee",
				"send_welcome_email": 0, "roles": [{"doctype": "Has Role", "role": "Employee"}],
			}).insert(ignore_permissions=True)

	def setUp(self):
		clear_employee_record_access_cache()

	def tearDown(self):
		frappe.set_user("Administrator")
		clear_employee_record_access_cache()

	def names(self, doctype, *keys):
		return {self.records[doctype][key] for key in keys}

	# -- list conditions ----------------------------------------------------------------

	def test_regular_employee_sees_only_own_record(self):
		"""AC1: a regular employee sees their own record and not a colleague's."""
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertEqual(visible_names(email("a"), doctype), self.names(doctype, "a"))
				self.assertEqual(visible_names(email("b"), doctype), self.names(doctype, "b"))

	def test_manager_sees_reports_down_the_tree(self):
		"""AC2: a manager sees own, direct and indirect reports and nobody else."""
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertEqual(
					visible_names(email("manager"), doctype), self.names(doctype, "manager", "a", "b")
				)
				self.assertEqual(
					visible_names(email("boss"), doctype), self.names(doctype, "boss", "manager", "a", "b")
				)

	def test_site_supervisor_sees_staff_on_the_site(self):
		"""AC2: a site supervisor sees staff on the site and nobody else."""
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertEqual(visible_names(email("site_sup"), doctype), self.names(doctype, "on_site"))

	def test_shift_supervisor_sees_staff_on_active_shift_only(self):
		"""AC2: an Active shift's supervisor sees its staff; an Inactive shift gives no access."""
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertEqual(visible_names(email("shift_sup"), doctype), self.names(doctype, "on_shift"))
				self.assertEqual(visible_names(email("old_shift_sup"), doctype), set())

	def test_project_manager_sees_staff_on_the_project(self):
		"""AC2: a project manager sees staff on the project."""
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertEqual(visible_names(email("proj_mgr"), doctype), self.names(doctype, "on_project"))

	def test_named_approver_sees_the_record(self):
		"""AC2/AC4: the approver named on the record sees it, via the doctype's approver fields."""
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertEqual(visible_names(email("approver"), doctype), self.names(doctype, "named"))

	def test_assignee_sees_the_record(self):
		"""An assigned user sees the record even if it belongs to nobody they supervise."""
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertEqual(visible_names(email("assignee"), doctype), self.names(doctype, "assigned"))

	def test_creator_sees_the_record(self):
		"""Rule 8: whoever created a record keeps seeing it, even when it belongs to an
		employee they do not supervise (a supervisor entering it on someone's behalf, or a
		user with no Employee at all)."""
		for doctype in DOCTYPES:
			for creator in ("a", "no_employee"):
				with self.subTest(doctype=doctype, creator=creator):
					clear_employee_record_access_cache()
					name = create_record(doctype, "owned_" + creator, self.stranger)
					self.addCleanup(frappe.db.delete, doctype, {"name": name})
					frappe.db.set_value(doctype, name, "owner", email(creator), update_modified=False)

					self.assertIn(name, visible_names(email(creator), doctype))
					self.assertNotIn(name, visible_names(email("b"), doctype))
					doc = frappe.get_doc(doctype, name)
					self.assertTrue(has_permission(doc, "read", email(creator)))
					self.assertFalse(has_permission(doc, "read", email("b")))

	def test_user_without_employee_sees_only_assigned_or_named(self):
		"""No Employee: no employee clause, so nothing unless named, assigned or created by them."""
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertEqual(visible_names(email("no_employee"), doctype), set())
				self.assertNotIn("`employee` in", get_permission_query_conditions(email("no_employee"), doctype))

	def test_full_access_roles_get_no_condition(self):
		"""AC3: Administrator, System Manager and a Document Access Role see everything."""
		self.assertTrue(has_full_access("Administrator"))
		user = frappe.get_doc("User", email("stranger"))
		for role in ("System Manager", ACCESS_ROLE):
			user.add_roles(role)
			frappe.clear_cache(user=email("stranger"))
			clear_employee_record_access_cache()
			for doctype in DOCTYPES:
				with self.subTest(role=role, doctype=doctype):
					self.assertTrue(has_full_access(email("stranger")))
					self.assertEqual(get_permission_query_conditions(email("stranger"), doctype), "")
					self.assertEqual(
						visible_names(email("stranger"), doctype), set(self.records[doctype].values())
					)
			user.remove_roles(role)
			frappe.clear_cache(user=email("stranger"))

	def test_values_are_escaped(self):
		"""AC5: a hostile user id cannot break out of the quoted value."""
		hostile = "x' or '1'='1@example.com"
		for doctype in DOCTYPES:
			condition = get_permission_query_conditions(hostile, doctype)
			self.assertNotIn("x' or", condition)
			self.assertIn("x\\' or", condition)

	def test_visible_employees_includes_self_and_tree(self):
		visible = get_visible_employees(email("manager"))
		self.assertEqual(set(visible), {self.manager, self.emp_a, self.emp_b})
		self.assertEqual(get_visible_employees(email("no_employee")), [])

	def test_approver_field_map_covers_all_doctypes(self):
		self.assertEqual(set(EMPLOYEE_RECORD_APPROVER_FIELDS), set(DOCTYPES))

	def test_attendance_request_wrapper_matches_new_rules(self):
		"""The old attendance_request entry point delegates to the shared rules."""
		self.assertEqual(
			attendance_request_wrapper(email("a")), get_permission_query_conditions(email("a"), "Attendance Request")
		)
		self.assertEqual(attendance_request_wrapper("Administrator"), "")

	# -- document permission ------------------------------------------------------------

	def doc(self, doctype, key):
		return frappe.get_doc(doctype, self.records[doctype][key])

	def test_has_permission_blocks_other_employees_record(self):
		"""AC1: opening another employee's record by URL is refused."""
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertTrue(has_permission(self.doc(doctype, "a"), "read", email("a")))
				self.assertFalse(has_permission(self.doc(doctype, "b"), "read", email("a")))
				self.assertFalse(has_permission(self.doc(doctype, "stranger"), "write", email("a")))

	def test_has_permission_follows_the_same_rules_as_the_list(self):
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertTrue(has_permission(self.doc(doctype, "a"), "read", email("manager")))
				self.assertTrue(has_permission(self.doc(doctype, "on_site"), "read", email("site_sup")))
				self.assertFalse(has_permission(self.doc(doctype, "on_old_shift"), "read", email("shift_sup")))
				self.assertTrue(has_permission(self.doc(doctype, "on_shift"), "read", email("shift_sup")))
				self.assertTrue(has_permission(self.doc(doctype, "on_project"), "read", email("proj_mgr")))
				self.assertTrue(has_permission(self.doc(doctype, "named"), "read", email("approver")))
				self.assertTrue(has_permission(self.doc(doctype, "assigned"), "read", email("assignee")))
				self.assertFalse(has_permission(self.doc(doctype, "a"), "read", email("no_employee")))

	def test_has_permission_defers_for_full_access_and_new_documents(self):
		for doctype in DOCTYPES:
			with self.subTest(doctype=doctype):
				self.assertIsNone(has_permission(self.doc(doctype, "b"), "read", "Administrator"))
				new_doc = frappe.new_doc(doctype)
				new_doc.employee = self.emp_a
				self.assertIsNone(has_permission(new_doc, "create", email("a")))
				self.assertIsNone(has_permission(new_doc, "read", email("a")))

	# -- mobile endpoints ---------------------------------------------------------------

	def test_mobile_shift_permission_get_list_filters_unchanged(self):
		"""AC4: the filters api/v1/shift_permission.py uses return the same rows as before."""
		doctype = "Shift Permission"
		own = create_record(doctype, "mobile_own", self.emp_a, shift_supervisor=self.approver)
		other = create_record(doctype, "mobile_other", self.emp_b, shift_supervisor=self.approver)
		# Remove them afterwards so the other tests' record sets are not affected
		self.addCleanup(frappe.db.delete, doctype, {"name": ["in", [own, other]]})

		for key in ("a", "approver"):
			frappe.get_doc("User", email(key)).add_roles("Shift Supervisor")

		cases = (
			(email("a"), {"docstatus": ["<", 2], "employee": self.emp_a}, {own}),
			(email("approver"), {"docstatus": ["<", 2], "shift_supervisor": self.approver}, {own, other}),
		)
		for user, filters, expected in cases:
			clear_employee_record_access_cache()
			unrestricted = {r.name for r in frappe.get_all(doctype, filters=filters)}
			frappe.set_user(user)
			restricted = {r.name for r in frappe.get_list(doctype, filters=filters, fields=["name"])}
			frappe.set_user("Administrator")
			with self.subTest(user=user):
				self.assertTrue(expected <= unrestricted)
				self.assertEqual(restricted, unrestricted)

	# -- system lookups that must ignore who triggered them ------------------------------

	def pending_shift_permission_outside_scope(self, key, date):
		"""A Pending Shift Permission for an employee user "b" cannot see, plus proof of that.
		User "b" gets Shift Supervisor, the realistic case: a supervisor role without full access,
		marking attendance for someone outside their own staff."""
		doctype = "Shift Permission"
		frappe.get_doc("User", email("b")).add_roles("Shift Supervisor")
		name = create_record(doctype, key, self.stranger, date=date, workflow_state="Pending")
		self.addCleanup(frappe.db.delete, doctype, {"name": name})
		clear_employee_record_access_cache()
		frappe.set_user(email("b"))
		hidden = name not in frappe.get_list(doctype, filters={"name": name}, pluck="name")
		frappe.set_user("Administrator")
		self.assertTrue(hidden, "user b must not see this record, or the test proves nothing")
		return name

	def test_mark_attendance_finds_pending_shift_permission_for_any_user(self):
		"""The Attendance list "Mark Attendance" dialog runs mark_bulk_attendance as the clicking
		user. Its pending Shift Permission lookup must not be narrowed by the visibility rules, or
		the employee is marked Absent despite a Shift Permission."""
		from one_fm.overrides import attendance

		date = "2031-01-15"
		name = self.pending_shift_permission_outside_scope("mark_attendance", date)

		class StopAfterLookup(Exception):
			pass

		approved = []

		def fake_approve(doc):
			approved.append(doc.name)
			raise StopAfterLookup

		real_get_value = frappe.db.get_value

		def get_value(doctype, *args, **kwargs):
			if doctype == "Shift Assignment":
				return frappe._dict(name="WI5808-SA")
			return real_get_value(doctype, *args, **kwargs)

		frappe.set_user(email("b"))
		try:
			with patch.object(attendance, "approve_shift_permission", side_effect=fake_approve), \
				patch.object(frappe.db, "get_value", side_effect=get_value):
				with self.assertRaises(StopAfterLookup):
					attendance.mark_for_shift_assignment(self.stranger, date)
		finally:
			frappe.set_user("Administrator")

		self.assertEqual(approved, [name])

	def test_attendance_check_excludes_shift_permission_for_any_user(self):
		"""get_absentees_on_date must exclude every employee with a Shift Permission that day,
		whoever runs it."""
		from one_fm.one_fm.doctype.attendance_check import attendance_check

		date = "2031-01-16"
		self.pending_shift_permission_outside_scope("attendance_check", date)

		def no_day_offs(doctype, *args, **kwargs):
			self.assertEqual(doctype, "Employee Schedule")
			return []

		captured = {}
		real_get_all = frappe.get_all

		def get_all(doctype, *args, **kwargs):
			if doctype == "Attendance":
				captured["excluded"] = kwargs["filters"]["employee"][1]
				return []
			return real_get_all(doctype, *args, **kwargs)

		frappe.set_user(email("b"))
		try:
			with patch.object(frappe.db, "get_list", side_effect=no_day_offs), \
				patch.object(attendance_check.frappe, "get_all", side_effect=get_all):
				attendance_check.get_absentees_on_date(date)
		finally:
			frappe.set_user("Administrator")

		self.assertIn(self.stranger, captured["excluded"])
