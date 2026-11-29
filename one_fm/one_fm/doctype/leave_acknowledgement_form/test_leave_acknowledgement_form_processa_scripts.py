# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Leave Acknowledgement Lifecycle process runs as script tasks, the patch
that hands the lifecycle to Processa, and the backfill of forms already open.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import now_datetime, nowdate

from one_fm.grd.processa import backfill_leave_acknowledgement_instances
from one_fm.patches.v15_0.move_leave_acknowledgement_lifecycle_to_processa import (
	execute as move_leave_acknowledgement_lifecycle,
)

FORM = "Leave Acknowledgement Form"
HR_TASK = "Action Leave Acknowledgement Form - HR Operator"
WORKFLOW = "Leave Acknowledgement Form"
RULES = ("Leave Acknowledgement Form - Pending Confirmation", "Leave Acknowledgement Form - Pending HR")
OPEN_STATES = ["Pending Confirmation", "Pending HR"]
EMPLOYEE = "LEAVE-ACK-PROBE-EMPLOYEE"

SCRIPTS = {
	"Assign HR Operator": """# The HR Operator confirms forms whose employee's Civil ID assurance level is not High.
# The operator is the user on the active "Action Leave Acknowledgement Form - HR Operator"
# Process Task, which the retired "Leave Acknowledgement Form - Pending HR" Assignment Rule used.
# With no active Process Task the task goes to the HR User role.
user = frappe.db.get_value(
	"Process Task",
	{
		"erp_document": "Leave Acknowledgement Form",
		"task": "Action Leave Acknowledgement Form - HR Operator",
		"is_active": 1,
	},
	"employee_user",
)
result["assigned_user"] = user or ""
result["assigned_role"] = "" if user else "HR User"
""",
	"Activate Acknowledgement": """# Runs after Set Approved (submit). The approved form becomes the employee's active
# acknowledgement and every other active form of the employee goes inactive.
# This replaces the Workflow's Approved state (is_active = 1) and the controller's on_submit.
frappe.db.set_value("Leave Acknowledgement Form", doc.name, "is_active", 1, update_modified=False)
frappe.db.set_value(
	"Leave Acknowledgement Form",
	{"employee": doc.employee, "is_active": 1, "name": ["!=", doc.name]},
	"is_active",
	0,
	update_modified=False,
)
""",
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": FORM,
		"context_docname": doc.name,
	}
	with patch("frappe.msgprint"):
		exec(SCRIPTS[script_name], namespace)
	return result


def make_form(employee, **values):
	"""Write a form straight to the table: the test site has no employee fixtures to link to."""
	now = now_datetime()
	doc = frappe.get_doc(
		{
			"doctype": FORM,
			"name": frappe.generate_hash(length=10),
			"employee": employee,
			"date": nowdate(),
			"docstatus": 0,
			"is_active": 0,
			"creation": now,
			"modified": now,
			"owner": "Administrator",
			"modified_by": "Administrator",
			**values,
		}
	)
	doc.db_insert()
	return doc


def make_instance(form_name, status="Active"):
	name = f"BPMN-LEAVE-ACK-TEST-{form_name}"
	frappe.get_doc(
		{
			"doctype": "BPMN Process Instance",
			"name": name,
			"context_doctype": FORM,
			"context_docname": form_name,
			"status": status,
		}
	).db_insert()
	return name


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestAssignHROperator(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.doc = make_form(EMPLOYEE)

	def tearDown(self):
		frappe.db.rollback()

	def _task(self):
		return frappe.db.get_value("Process Task", {"task": HR_TASK, "erp_document": FORM}, "name")

	def test_an_active_task_gives_its_user(self):
		if not self._task():
			now = now_datetime()
			frappe.get_doc(
				{
					"doctype": "Process Task",
					"name": "P-TASK-LEAVE-ACK-PROBE",
					"task": HR_TASK,
					"erp_document": FORM,
					"creation": now,
					"modified": now,
					"owner": "Administrator",
					"modified_by": "Administrator",
				}
			).db_insert()
		frappe.db.set_value("Process Task", {"task": HR_TASK}, "is_active", 0)
		frappe.db.set_value("Process Task", self._task(), {"is_active": 1, "employee_user": "Administrator"})

		out = run("Assign HR Operator", self.doc)

		self.assertEqual(out, {"assigned_user": "Administrator", "assigned_role": ""})

	def test_no_active_task_gives_the_hr_user_role(self):
		for name in frappe.get_all("Process Task", filters={"task": HR_TASK}, pluck="name"):
			frappe.db.set_value("Process Task", name, "is_active", 0)

		out = run("Assign HR Operator", self.doc)

		self.assertEqual(out, {"assigned_user": "", "assigned_role": "HR User"})


class TestActivateAcknowledgement(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete(FORM, {"employee": EMPLOYEE})

	def tearDown(self):
		frappe.db.rollback()

	def test_the_approved_form_becomes_the_only_active_one(self):
		earlier = make_form(EMPLOYEE, is_active=1)
		approved = make_form(EMPLOYEE)
		other = make_form("OTHER-EMPLOYEE-PROBE", is_active=1)

		run("Activate Acknowledgement", approved)

		self.assertEqual(frappe.db.get_value(FORM, approved.name, "is_active"), 1)
		self.assertEqual(frappe.db.get_value(FORM, earlier.name, "is_active"), 0)
		self.assertEqual(frappe.db.get_value(FORM, other.name, "is_active"), 1)

	def test_modified_does_not_change(self):
		earlier = make_form(EMPLOYEE, is_active=1)
		approved = make_form(EMPLOYEE)
		for form in (earlier, approved):
			frappe.db.set_value(FORM, form.name, "modified", "2020-01-01 00:00:00", update_modified=False)
		before = {f.name: frappe.db.get_value(FORM, f.name, "modified") for f in (earlier, approved)}

		run("Activate Acknowledgement", approved)

		for name, modified in before.items():
			self.assertEqual(frappe.db.get_value(FORM, name, "modified"), modified)


class TestMoveLeaveAcknowledgementLifecycle(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete(FORM, {"employee": EMPLOYEE})

	def tearDown(self):
		frappe.db.rollback()

	def _switch_on_workflow_and_rules(self):
		if frappe.db.exists("Workflow", WORKFLOW):
			frappe.db.set_value("Workflow", WORKFLOW, "is_active", 1)
		else:
			frappe.get_doc(
				{
					"doctype": "Workflow",
					"name": WORKFLOW,
					"workflow_name": WORKFLOW,
					"document_type": FORM,
					"workflow_state_field": "workflow_state",
					"is_active": 1,
				}
			).db_insert()
		for rule in RULES:
			if frappe.db.exists("Assignment Rule", rule):
				frappe.db.set_value("Assignment Rule", rule, "disabled", 0)
			else:
				frappe.get_doc(
					{"doctype": "Assignment Rule", "name": rule, "document_type": FORM, "disabled": 0}
				).db_insert()

	def test_the_patch_retires_the_rules_and_cancels_open_todos_only(self):
		self._switch_on_workflow_and_rules()
		open_one = make_form(EMPLOYEE, workflow_state="Pending Confirmation")
		open_two = make_form(EMPLOYEE, workflow_state="Pending HR")
		approved = make_form(EMPLOYEE, workflow_state="Approved", is_active=1)
		todo = frappe.get_doc(
			{
				"doctype": "ToDo",
				"reference_type": FORM,
				"reference_name": open_one.name,
				"allocated_to": "Administrator",
				"description": "probe",
				"status": "Open",
			}
		).insert(ignore_permissions=True)
		before = {
			f.name: frappe.db.get_value(FORM, f.name, ["workflow_state", "docstatus", "is_active"])
			for f in (open_one, open_two, approved)
		}

		move_leave_acknowledgement_lifecycle()

		self.assertEqual(frappe.db.get_value("Workflow", WORKFLOW, "is_active"), 0)
		for rule in RULES:
			self.assertEqual(frappe.db.get_value("Assignment Rule", rule, "disabled"), 1)
		self.assertEqual(frappe.db.get_value("ToDo", todo.name, "status"), "Cancelled")
		for name, values in before.items():
			self.assertEqual(
				frappe.db.get_value(FORM, name, ["workflow_state", "docstatus", "is_active"]), values
			)


class TestBackfillLeaveAcknowledgementInstances(FrappeTestCase):
	STARTER = "processa.processa_engine.instances.starting.start_process"

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete(FORM, {"workflow_state": ["in", OPEN_STATES]})
		self.with_instance = make_form(EMPLOYEE, workflow_state="Pending HR")
		self.without_instance = make_form(EMPLOYEE, workflow_state="Pending Confirmation")
		make_instance(self.with_instance.name)

	def tearDown(self):
		frappe.db.rollback()

	def _starter(self):
		def start(model, doctype, name, *args):
			make_instance(name)

		return start

	def test_it_starts_one_instance_and_a_second_run_starts_none(self):
		with patch(self.STARTER, side_effect=self._starter()) as start, patch("frappe.db.commit"):
			backfill_leave_acknowledgement_instances()
			backfill_leave_acknowledgement_instances()

		start.assert_called_once_with(
			"Leave Acknowledgement Lifecycle - v1", FORM, self.without_instance.name
		)

	def test_initial_data_is_passed_through(self):
		with patch(self.STARTER, side_effect=self._starter()) as start, patch("frappe.db.commit"):
			backfill_leave_acknowledgement_instances('{"civil_id_assurance_level": "Backfill"}')

		start.assert_called_once_with(
			"Leave Acknowledgement Lifecycle - v1",
			FORM,
			self.without_instance.name,
			'{"civil_id_assurance_level": "Backfill"}',
		)

	def test_a_failure_is_logged_and_does_not_stop_the_run(self):
		second = make_form(EMPLOYEE, workflow_state="Pending HR")
		calls = []

		def start(model, doctype, name, *args):
			calls.append(name)
			if len(calls) == 1:
				raise frappe.ValidationError("probe")
			make_instance(name)

		with (
			patch(self.STARTER, side_effect=start),
			patch("frappe.db.commit"),
			patch("frappe.db.rollback"),
			patch("frappe.log_error") as log_error,
		):
			backfill_leave_acknowledgement_instances()

		self.assertCountEqual(calls, [self.without_instance.name, second.name])
		self.assertEqual(log_error.call_count, 1)
