# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase


class TestProjectManpowerRequest(FrappeTestCase):
	def setUp(self):
		self.test_email = f"test_recruiter_{frappe.generate_hash(length=8)}@example.com"
		self.recruiter = _make_user(self.test_email, "Recruiter")
		
		# Ensure a project exists to satisfy mandatory validation on New Project reason
		project = frappe.db.get_value("Project", {}, "name")
		if not project:
			project_doc = frappe.get_doc({
				"doctype": "Project",
				"project_name": "Test Project"
			})
			# Project requires a Company, which a bare test site may not have
			project_doc.flags.ignore_mandatory = True
			project_doc.insert(ignore_permissions=True)
			project = project_doc.name

		self.pmr = frappe.get_doc({
			"doctype": "Project Manpower Request",
			"title": "Test PMR Recruitment",
			"reason": "New Project",
			"count": 1,
			"recruiter": self.recruiter,
			"project_allocation": project
		})
		self.pmr.flags.ignore_mandatory = True
		self.pmr.insert(ignore_permissions=True)

	def tearDown(self):
		frappe.db.rollback()

	def test_assign_recruiter_creates_todo_only_once(self):
		# Initially assigned
		self.pmr.assign_recruiter()
		
		todos = frappe.get_all("ToDo", {
			"reference_type": "Project Manpower Request",
			"reference_name": self.pmr.name,
			"allocated_to": self.recruiter,
			"status": "Open"
		})
		
		self.assertEqual(len(todos), 1)
		
		# Second assignment attempt should not create a duplicate
		self.pmr.assign_recruiter()
		
		todos_after = frappe.get_all("ToDo", {
			"reference_type": "Project Manpower Request",
			"reference_name": self.pmr.name,
			"allocated_to": self.recruiter,
			"status": "Open"
		})
		
		self.assertEqual(len(todos_after), 1)

	def test_gender_and_nationality_select_fields(self):
		meta = frappe.get_meta("Project Manpower Request")
		
		# Gender field check
		gender_df = meta.get_field("gender")
		self.assertEqual(gender_df.fieldtype, "Autocomplete")
		gender_opts = gender_df.options.split("\n")
		self.assertIn("Any", gender_opts)
		self.assertIn("Male", gender_opts)
		self.assertIn("Female", gender_opts)
		
		# Nationality field check
		nationality_df = meta.get_field("nationality")
		self.assertEqual(nationality_df.fieldtype, "Autocomplete")
		nationality_opts = nationality_df.options.split("\n")
		self.assertIn("Any", nationality_opts)
		self.assertIn("African", nationality_opts)
		self.assertIn("Asian", nationality_opts)
		
		# Check that custom records do NOT exist universally in the DB
		self.assertFalse(frappe.db.exists("Nationality", "Any"))
		self.assertFalse(frappe.db.exists("Nationality", "African"))
		self.assertFalse(frappe.db.exists("Nationality", "Asian"))
		self.assertFalse(frappe.db.exists("Gender", "Any"))

	def test_get_autocomplete_options(self):
		from one_fm.one_fm.doctype.project_manpower_request.project_manpower_request import get_autocomplete_options
		frappe.set_user("Administrator")
		res = get_autocomplete_options()
		self.assertIn("nationalities", res)
		self.assertIn("genders", res)
		self.assertTrue(len(res["nationalities"]) > 0)
		self.assertTrue(len(res["genders"]) > 0)

	def test_awaiting_recruiter_saves_without_erf_or_recruiter(self):
		self.pmr.flags.ignore_mandatory = False
		self.pmr.designation = frappe.db.get_value("Designation", {}, "name")
		self.pmr.recruiter = None
		self.pmr.erf = None
		self.pmr.workflow_state = "Awaiting Recruiter Approval"
		self.pmr.save()

		self.assertEqual(frappe.db.get_value(self.pmr.doctype, self.pmr.name, "workflow_state"), "Awaiting Recruiter Approval")

	def test_in_process_still_requires_erf(self):
		self.pmr.flags.ignore_mandatory = False
		self.pmr.designation = frappe.db.get_value("Designation", {}, "name")
		self.pmr.erf = None
		self.pmr.workflow_state = "In Process"

		with self.assertRaises(frappe.ValidationError) as context:
			self.pmr.save()
		self.assertIn("erf", str(context.exception).lower())

	def test_validate_change_request_reason(self):
		# Setup initial workflow state as Awaiting Recruiter Approval
		self.pmr.workflow_state = "Awaiting Recruiter Approval"
		self.pmr.save(ignore_permissions=True)
		
		# Attempt to transition back to Draft without a reason - should raise ValidationError
		self.pmr.workflow_state = "Draft"
		self.pmr.reason_for_rejection = None
		self.assertRaises(frappe.ValidationError, self.pmr.save, ignore_permissions=True)
		
		# Reload to avoid TimestampMismatchError after the failed save
		self.pmr = frappe.get_doc("Project Manpower Request", self.pmr.name)
		self.pmr.flags.ignore_mandatory = True
		
		# Transition back to Draft with a reason - should succeed
		self.pmr.workflow_state = "Draft"
		self.pmr.reason_for_rejection = "Please clarify details"
		self.pmr.save(ignore_permissions=True)
		self.assertEqual(self.pmr.workflow_state, "Draft")
		self.assertEqual(self.pmr.reason_for_rejection, "Please clarify details")

		# Now test for In Process state transition to Draft
		self.pmr = frappe.get_doc("Project Manpower Request", self.pmr.name)
		self.pmr.flags.ignore_mandatory = True
		frappe.db.set_value("Project Manpower Request", self.pmr.name, "workflow_state", "In Process")
		self.pmr.reload()

		# Transition from In Process back to Draft WITHOUT a reason - should succeed
		self.pmr.workflow_state = "Draft"
		self.pmr.reason_for_rejection = None
		self.pmr.save(ignore_permissions=True)
		self.assertEqual(self.pmr.workflow_state, "Draft")

	def test_conditional_project_mandatory(self):
		# Use a designation name from database or create one to avoid mandatory field error
		designation = frappe.db.get_value("Designation", {}, "name")
		if not designation:
			doc = frappe.get_doc({"doctype": "Designation", "designation_name": "Test Designation"})
			doc.insert(ignore_permissions=True)
			designation = doc.name
		self.pmr.designation = designation
		
		# Test success case: project_allocation is optional for exempt reasons
		self.pmr.reason = "Annual Leave Reliever"
		self.pmr.project_allocation = None
		self.pmr.flags.ignore_mandatory = False
		self.pmr.save(ignore_permissions=True)
		self.assertEqual(self.pmr.project_allocation, None)
		
		# Test fail case: project_allocation is mandatory for non-exempt reasons
		self.pmr.reason = "New Project"
		self.pmr.project_allocation = None
		self.assertRaises(frappe.MandatoryError, self.pmr.save, ignore_permissions=True)

	def test_reassign_owner_on_change_request(self):
		"""assign_recruiter() re-confirms the recruiter's assignment on every
		save regardless of workflow_state -- without reassign_owner_on_change_request(),
		a PMR sent back to Draft via "Request Change" would stay assigned to
		the recruiter instead of going back to whoever raised it."""
		t4_admin = _make_user(f"test_t4admin_{frappe.generate_hash(length=8)}@example.com", "T4 Admin")

		resignation = frappe.get_doc({
			"doctype": "Employee Resignation",
			"t4_admin": t4_admin,
		})
		resignation.flags.ignore_mandatory = True
		resignation.insert()

		self.pmr.employee_resignation = resignation.name
		self.pmr.workflow_state = "Awaiting Recruiter Approval"
		self.pmr.save()

		recruiter_todo_open = frappe.db.exists("ToDo", {
			"reference_type": "Project Manpower Request", "reference_name": self.pmr.name,
			"allocated_to": self.recruiter, "status": "Open"
		})
		self.assertTrue(recruiter_todo_open)

		self.pmr.workflow_state = "Draft"
		self.pmr.reason_for_rejection = "Please clarify details"
		self.pmr.flags.ignore_mandatory = True
		self.pmr.save()

		recruiter_todo_still_open = frappe.db.exists("ToDo", {
			"reference_type": "Project Manpower Request", "reference_name": self.pmr.name,
			"allocated_to": self.recruiter, "status": "Open"
		})
		self.assertFalse(recruiter_todo_still_open)

		t4_admin_todo_open = frappe.db.exists("ToDo", {
			"reference_type": "Project Manpower Request", "reference_name": self.pmr.name,
			"allocated_to": t4_admin, "status": "Open"
		})
		self.assertTrue(t4_admin_todo_open)

	def test_close_owner_assignment_on_submit(self):
		"""The reverse direction: once T4 Admin submits to the recruiter
		(Draft -> Awaiting Recruiter Approval), their own ToDo should close
		instead of sitting open alongside the recruiter's."""
		t4_admin = _make_user(f"test_t4admin2_{frappe.generate_hash(length=8)}@example.com", "T4 Admin")

		resignation = frappe.get_doc({
			"doctype": "Employee Resignation",
			"t4_admin": t4_admin,
		})
		resignation.flags.ignore_mandatory = True
		resignation.insert()

		self.pmr.employee_resignation = resignation.name
		self.pmr.save()

		from frappe.desk.form.assign_to import add as add_assignment
		add_assignment({
			"doctype": "Project Manpower Request",
			"name": self.pmr.name,
			"assign_to": [t4_admin],
		})

		self.pmr.workflow_state = "Awaiting Recruiter Approval"
		self.pmr.save()

		t4_admin_todo_open = frappe.db.exists("ToDo", {
			"reference_type": "Project Manpower Request", "reference_name": self.pmr.name,
			"allocated_to": t4_admin, "status": "Open"
		})
		self.assertFalse(t4_admin_todo_open)

		recruiter_todo_open = frappe.db.exists("ToDo", {
			"reference_type": "Project Manpower Request", "reference_name": self.pmr.name,
			"allocated_to": self.recruiter, "status": "Open"
		})
		self.assertTrue(recruiter_todo_open)

	def test_reassign_falls_back_to_project_manager_for_operations(self):
		"""Operations-route resignations have no T4 Admin at all --
		reassignment on "Request Change" must fall back to Project Manager,
		the universal final approver for both branches."""
		project_manager = _make_user(f"test_pm_{frappe.generate_hash(length=8)}@example.com", "Project Manager")

		resignation = frappe.get_doc({
			"doctype": "Employee Resignation",
			"project_manager": project_manager,
		})
		resignation.flags.ignore_mandatory = True
		resignation.insert()

		self.pmr.employee_resignation = resignation.name
		self.pmr.workflow_state = "Awaiting Recruiter Approval"
		self.pmr.save()

		self.pmr.workflow_state = "Draft"
		self.pmr.reason_for_rejection = "Please clarify details"
		self.pmr.flags.ignore_mandatory = True
		self.pmr.save()

		recruiter_todo_still_open = frappe.db.exists("ToDo", {
			"reference_type": "Project Manpower Request", "reference_name": self.pmr.name,
			"allocated_to": self.recruiter, "status": "Open"
		})
		self.assertFalse(recruiter_todo_still_open)

		pm_todo_open = frappe.db.exists("ToDo", {
			"reference_type": "Project Manpower Request", "reference_name": self.pmr.name,
			"allocated_to": project_manager, "status": "Open"
		})
		self.assertTrue(pm_todo_open)

	def test_actual_deployment_date_calculation(self):
		# Case 1: reason is not Exit, both deployment_date and ojt_days are set
		self.pmr.reason = "Annual Leave Reliever"
		self.pmr.deployment_date = "2026-07-01"
		self.pmr.ojt_days = 5
		self.pmr.save()
		self.assertEqual(str(self.pmr.actual_recruiters_deployment_date), "2026-06-26")

		# Case 2: reason is Exit
		self.pmr.reason = "Exit"
		self.pmr.deployment_date = "2026-07-01"
		self.pmr.ojt_days = 5
		self.pmr.save()
		self.assertIsNone(self.pmr.actual_recruiters_deployment_date)

	def test_zz_debug(self):  # TEMP DEBUG
		import traceback
		out = []
		names = [n for n in dir(self) if n.startswith("test_") and n != "test_zz_debug"]
		for n in names:
			try:
				frappe.db.rollback()
				self.setUp()
				getattr(self, n)()
				out.append(n + " ok")
			except Exception as e:
				frames = [f"{f.filename.split('apps/')[-1]}:{f.lineno}:{f.name}" for f in traceback.extract_tb(e.__traceback__) if "site-packages" not in f.filename and "frappe/database" not in f.filename and "query_builder" not in f.filename]
				out.append(f"{n[:40]} @ " + " > ".join(frames[-4:]))
		self.fail("DEBUG " + " || ".join(out))

	# --- An employee can close only one PMR (HD-1958022) ---
	# The checks only compare employee IDs, and a bare test site may have no
	# Employee records, so these tests use made-up IDs and skip link validation.

	def _active_employees(self, count=1):
		suffix = frappe.generate_hash(length=6)
		return [f"TEST-EMP-{suffix}-{i}" for i in range(count)]

	def _make_second_pmr(self):
		pmr = frappe.get_doc({
			"doctype": "Project Manpower Request",
			"title": "Test PMR Recruitment B",
			"reason": "New Project",
			"count": 1,
			"recruiter": self.recruiter,
			"project_allocation": self.pmr.project_allocation,
		})
		pmr.flags.ignore_mandatory = True
		pmr.flags.ignore_links = True
		pmr.insert(ignore_permissions=True)
		return pmr

	def _link_employee(self, pmr, employee):
		pmr.flags.ignore_links = True
		pmr.append("fulfilled_by_employees", {"employee": employee})
		pmr.save(ignore_permissions=True)

	def _reload_pmr(self, name):
		pmr = frappe.get_doc("Project Manpower Request", name)
		pmr.flags.ignore_mandatory = True
		pmr.flags.ignore_links = True
		return pmr

	def _insert_child_row(self, pmr_name, employee, docstatus=0):
		"""Insert a PMR Fulfilled Employee row straight into the table, skipping validate()."""
		now = frappe.utils.now()
		frappe.get_doc({
			"doctype": "PMR Fulfilled Employee",
			"name": frappe.generate_hash(length=10),
			"parent": pmr_name,
			"parenttype": "Project Manpower Request",
			"parentfield": "fulfilled_by_employees",
			"idx": 1,
			"employee": employee,
			"docstatus": docstatus,
			"owner": "Administrator",
			"modified_by": "Administrator",
			"creation": now,
			"modified": now,
		}).db_insert()

	def test_same_employee_twice_in_one_pmr_blocked(self):
		employee = self._active_employees()[0]
		self.pmr.flags.ignore_links = True
		self.pmr.append("fulfilled_by_employees", {"employee": employee})
		self.pmr.append("fulfilled_by_employees", {"employee": employee})

		with self.assertRaises(frappe.ValidationError) as context:
			self.pmr.save(ignore_permissions=True)
		self.assertIn(employee, str(context.exception))

	def test_employee_on_another_active_pmr_blocked(self):
		employee = self._active_employees()[0]
		pmr_b = self._make_second_pmr()
		self._link_employee(pmr_b, employee)

		self.pmr.flags.ignore_links = True
		self.pmr.append("fulfilled_by_employees", {"employee": employee})
		with self.assertRaises(frappe.ValidationError) as context:
			self.pmr.save(ignore_permissions=True)
		self.assertIn(pmr_b.name, str(context.exception))

	def test_employee_on_cancelled_pmr_allowed(self):
		employee = self._active_employees()[0]
		pmr_b = self._make_second_pmr()
		self._link_employee(pmr_b, employee)
		pmr_b.db_set("workflow_state", "Cancelled", update_modified=False)

		self._link_employee(self.pmr, employee)
		self.assertEqual(
			frappe.db.count("PMR Fulfilled Employee", {"parent": self.pmr.name, "employee": employee}), 1
		)

	def test_employee_on_rejected_pmr_allowed(self):
		employee = self._active_employees()[0]
		pmr_b = self._make_second_pmr()
		self._link_employee(pmr_b, employee)
		pmr_b.db_set("workflow_state", "Rejected", update_modified=False)

		self._link_employee(self.pmr, employee)
		self.assertEqual(
			frappe.db.count("PMR Fulfilled Employee", {"parent": self.pmr.name, "employee": employee}), 1
		)

	def test_legacy_duplicate_does_not_block_other_edits(self):
		employee = self._active_employees()[0]
		pmr_b = self._make_second_pmr()
		self._link_employee(pmr_b, employee)

		# A double link that predates the check: put the row in without validate()
		self._insert_child_row(self.pmr.name, employee)

		pmr = self._reload_pmr(self.pmr.name)
		self.assertEqual(len(pmr.fulfilled_by_employees), 1)
		pmr.priority = "High"
		pmr.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Project Manpower Request", pmr.name, "priority"), "High")

	def test_update_after_submit_blocks_new_duplicate(self):
		existing, clashing = self._active_employees(2)
		pmr_b = self._make_second_pmr()
		self._link_employee(pmr_b, clashing)

		# Bring self.pmr to submitted + Completed with a different, valid employee
		self._insert_child_row(self.pmr.name, existing, docstatus=1)
		frappe.db.set_value(
			"Project Manpower Request", self.pmr.name,
			{"docstatus": 1, "workflow_state": "Completed"}, update_modified=False,
		)
		pmr = self._reload_pmr(self.pmr.name)
		pmr.flags.ignore_mandatory = False
		self.assertEqual(pmr.docstatus, 1)

		pmr.count = 2
		pmr.append("fulfilled_by_employees", {"employee": clashing})
		with self.assertRaises(frappe.ValidationError) as context:
			pmr.save()
		self.assertIn(pmr_b.name, str(context.exception))

def _make_user(email, first_name="Test"):
	if frappe.db.exists("User", email):
		return email
	user = frappe.get_doc({
		"doctype": "User",
		"email": email,
		"first_name": first_name,
		"send_welcome_email": 0
	})
	user.insert(ignore_permissions=True)
	return user.name
