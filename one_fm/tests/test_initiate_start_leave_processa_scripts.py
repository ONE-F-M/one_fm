# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Initiate Start Leave timer maps run.

The scripts live on the site and move between sites with the process export, so their bodies
are mirrored here. test_site_scripts_match_this_file catches a site copy that has drifted.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase


SCRIPTS = {
	"Evaluate Leave Start Today": """# The submitted, Approved leaves that start today and whose Leave Type has "Update Employee Status
# to Vacation" ticked. The next steps read result["leaves_starting"].
today = frappe.utils.getdate()
leave_types = frappe.get_all(
	"Leave Type", filters={"custom_update_employee_status_to_vacation": 1}, pluck="name"
)
leaves = frappe.get_all(
	"Leave Application",
	filters={
		"status": "Approved",
		"docstatus": 1,
		"from_date": today,
		"leave_type": ["in", leave_types or [""]],
	},
	fields=["name", "employee", "from_date", "to_date", "custom_reliever_"],
)

result["leaves_starting"] = [
	{
		"name": leave.name,
		"employee": leave.employee,
		"from_date": str(leave.from_date),
		"to_date": str(leave.to_date),
		"reliever": leave.custom_reliever_ or "",
	}
	for leave in leaves
]
result["leaves_starting_count"] = len(leaves)
result["reliever_count"] = len([leave for leave in leaves if leave.custom_reliever_])
""",
	"Set Employee Status Vacation": """# Set each employee whose leave starts today to Vacation. A direct write, as today: the Employee
# controller does not run.
count = 0
for leave in task_data.get("leaves_starting") or []:
	try:
		frappe.db.set_value("Employee", leave["employee"], "status", "Vacation")
		count += 1
	except Exception:
		frappe.log_error(message=frappe.get_traceback(), title="Error occurred while trying to reassign duties")

result["set_to_vacation"] = count
""",
	"Assign Responsibilities to Reliever": """# For each leave starting today with a reliever, create the Reliever Assignment. Its controller moves
# the employee's roles, open ToDos, single-doctype links and department approvals to the reliever.
assigned = []
for leave in task_data.get("leaves_starting") or []:
	if not leave.get("reliever"):
		continue
	try:
		reliever_assignment = frappe.new_doc("Reliever Assignment")
		reliever_assignment.leave_application = leave["name"]
		reliever_assignment.save()
		assigned.append(leave["name"])
	except Exception:
		frappe.log_error(title="ERROR ASSIGNING RECORDS", message=frappe.get_traceback())

result["reliever_assignments"] = assigned
""",
	"Delete Employee Schedule Rows": """# Delete the Employee Schedule rows that fall inside each starting leave (from date to to date).
# A direct delete, as today: Employee Schedule hooks do not run.
deleted_for = []
for leave in task_data.get("leaves_starting") or []:
	try:
		frappe.db.delete(
			"Employee Schedule",
			{"employee": leave["employee"], "date": ["between", [leave["from_date"], leave["to_date"]]]},
		)
		deleted_for.append(leave["employee"])
	except Exception:
		frappe.log_error(message=frappe.get_traceback(), title="Error occurred while trying to reassign duties")

result["schedules_cleared_for"] = deleted_for
""",
	"Set Out Of Office and Calendar Event": """# Daily: for every Approved leave that covers today and whose Leave Type has "Update Employee Status
# to Vacation" ticked, set the employee's Gmail out-of-office reply (naming the reliever) and add a
# Google Calendar out-of-office event. add_calendar_event saves the event id on the Leave Application.
# Google calls for every leave in progress take longer than the 5-minute timer sweep, so the map pass
# only queues this same script on the long queue. The queued pass has in_background set and does the work.
if not task_data.get("in_background"):
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=800,
		job_id="Set Out Of Office and Calendar Event",
		deduplicate=True,
		script_name="Set Out Of Office and Calendar Event",
	)
	result["out_of_office_queued"] = True
else:
	from one_fm.utils import add_calendar_event, set_out_of_office

	today = frappe.utils.getdate()
	leave_types = frappe.get_all(
		"Leave Type", filters={"custom_update_employee_status_to_vacation": 1}, pluck="name"
	)
	leaves = frappe.get_all(
		"Leave Application",
		filters={
			"from_date": ["<=", today],
			"to_date": [">=", today],
			"status": "Approved",
			"leave_type": ["in", leave_types or [""]],
		},
		fields=[
			"employee.user_id as user_id",
			"employee.employee_name as employee_name",
			"from_date",
			"to_date",
			"custom_reliever_",
			"name",
		],
	)

	for leave in leaves:
		if not leave.user_id:
			continue
		reliever_name = ""
		reliever_user = ""
		if leave.custom_reliever_:
			reliever_name, reliever_user = frappe.db.get_value(
				"Employee", leave.custom_reliever_, ["employee_name", "user_id"]
			) or ("", "")
		set_out_of_office(
			leave.user_id, leave.from_date, leave.to_date, reliever_name or "", reliever_user or "", leave.employee_name
		)
		add_calendar_event(leave.user_id, leave.from_date, leave.to_date, leave.employee_name, leave.name)
""",
	"Transfer Submitted Handover Items": """# Daily at 23:45: transfer the items of every Submitted Leave Handover whose leave has started and not
# yet ended (leave start date <= today < resumption date) to their relievers.
today = frappe.utils.today()
handover_names = frappe.get_all(
	"Leave Handover",
	filters={
		"leave_start_date": ["<=", today],
		"resumption_date": [">", today],
		"status": "Submitted",
	},
	pluck="name",
)
for handover_name in handover_names:
	frappe.get_doc("Leave Handover", handover_name).action_handover()

result["transferred_handovers"] = handover_names
""",
}


def run(script_name, **task_data):
	"""Run a script the way a timer-started Processa instance does (no document) and return its result."""
	result = {}
	namespace = {"frappe": frappe, "doc": None, "task_data": task_data, "result": result, "bpmn_id": "test"}
	exec(SCRIPTS[script_name], namespace)
	return result


LEAVE = {"name": "HR-LAP-TEST-1", "employee": "HR-EMP-1", "from_date": "2026-12-01", "to_date": "2026-12-10", "reliever": "HR-EMP-2"}


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestEvaluateLeaveStartToday(FrappeTestCase):
	def evaluate(self, flagged_types, leaves):
		calls = {}

		def get_all(doctype, **kwargs):
			calls[doctype] = kwargs
			return flagged_types if doctype == "Leave Type" else leaves

		with patch("frappe.get_all", side_effect=get_all):
			result = run("Evaluate Leave Start Today")
		return result, calls

	def test_flagged_leave_starting_today_is_picked(self):
		leave = frappe._dict(name="HR-LAP-TEST-1", employee="HR-EMP-1", from_date="2026-12-01", to_date="2026-12-10", custom_reliever_="HR-EMP-2")
		result, calls = self.evaluate(["Annual Leave"], [leave])
		filters = calls["Leave Application"]["filters"]
		self.assertEqual(filters["leave_type"], ["in", ["Annual Leave"]])
		self.assertEqual(filters["from_date"], frappe.utils.getdate())
		self.assertEqual((filters["status"], filters["docstatus"]), ("Approved", 1))
		self.assertEqual(result["leaves_starting"], [LEAVE])
		self.assertEqual((result["leaves_starting_count"], result["reliever_count"]), (1, 1))

	def test_no_flagged_leave_type_matches_nothing(self):
		result, calls = self.evaluate([], [])
		self.assertEqual(calls["Leave Application"]["filters"]["leave_type"], ["in", [""]])
		self.assertEqual((result["leaves_starting_count"], result["reliever_count"]), (0, 0))


class TestSetEmployeeStatusVacation(FrappeTestCase):
	def test_sets_each_employee_to_vacation(self):
		with patch("frappe.db.set_value") as set_value:
			result = run("Set Employee Status Vacation", leaves_starting=[LEAVE])
		set_value.assert_called_once_with("Employee", "HR-EMP-1", "status", "Vacation")
		self.assertEqual(result["set_to_vacation"], 1)


class TestAssignResponsibilitiesToReliever(FrappeTestCase):
	def test_creates_reliever_assignment_only_with_reliever(self):
		without_reliever = dict(LEAVE, name="HR-LAP-TEST-2", reliever="")
		with patch("frappe.new_doc") as new_doc:
			result = run("Assign Responsibilities to Reliever", leaves_starting=[LEAVE, without_reliever])
		new_doc.assert_called_once_with("Reliever Assignment")
		new_doc.return_value.save.assert_called_once()
		self.assertEqual(new_doc.return_value.leave_application, "HR-LAP-TEST-1")
		self.assertEqual(result["reliever_assignments"], ["HR-LAP-TEST-1"])

	def test_a_failure_is_logged_and_skipped(self):
		with patch("frappe.new_doc", side_effect=frappe.ValidationError("x")), patch("frappe.log_error") as log_error:
			result = run("Assign Responsibilities to Reliever", leaves_starting=[LEAVE])
		log_error.assert_called_once()
		self.assertEqual(result["reliever_assignments"], [])


class TestDeleteEmployeeScheduleRows(FrappeTestCase):
	def test_deletes_schedules_inside_the_leave(self):
		with patch("frappe.db.delete") as delete:
			result = run("Delete Employee Schedule Rows", leaves_starting=[LEAVE])
		delete.assert_called_once_with(
			"Employee Schedule", {"employee": "HR-EMP-1", "date": ["between", ["2026-12-01", "2026-12-10"]]}
		)
		self.assertEqual(result["schedules_cleared_for"], ["HR-EMP-1"])


class TestSetOutOfOfficeAndCalendarEvent(FrappeTestCase):
	def test_map_pass_only_queues(self):
		with patch("frappe.enqueue") as enqueue, patch("one_fm.utils.set_out_of_office") as set_out_of_office:
			result = run("Set Out Of Office and Calendar Event")
		self.assertEqual(enqueue.call_args.args[0], "one_fm.grd.processa.run_server_script_in_background")
		self.assertEqual(enqueue.call_args.kwargs["queue"], "long")
		set_out_of_office.assert_not_called()
		self.assertTrue(result["out_of_office_queued"])

	def test_background_pass_sets_reply_and_event(self):
		leave = frappe._dict(user_id="emp@example.com", employee_name="Emp", from_date="2026-12-01", to_date="2026-12-10", custom_reliever_="HR-EMP-2", name="HR-LAP-TEST-1")
		no_user = frappe._dict(leave, user_id=None, name="HR-LAP-TEST-2")
		with patch("frappe.get_all", side_effect=lambda doctype, **kw: ["Annual Leave"] if doctype == "Leave Type" else [leave, no_user]), \
				patch("frappe.db.get_value", return_value=("Rel", "rel@example.com")), \
				patch("one_fm.utils.set_out_of_office") as set_out_of_office, \
				patch("one_fm.utils.add_calendar_event") as add_calendar_event:
			run("Set Out Of Office and Calendar Event", in_background=True)
		set_out_of_office.assert_called_once_with("emp@example.com", "2026-12-01", "2026-12-10", "Rel", "rel@example.com", "Emp")
		add_calendar_event.assert_called_once_with("emp@example.com", "2026-12-01", "2026-12-10", "Emp", "HR-LAP-TEST-1")


class TestTransferSubmittedHandoverItems(FrappeTestCase):
	def test_transfers_submitted_handover_inside_its_dates(self):
		with patch("frappe.get_all", return_value=["LH-1"]) as get_all, patch("frappe.get_doc") as get_doc:
			result = run("Transfer Submitted Handover Items")
		today = frappe.utils.today()
		self.assertEqual(
			get_all.call_args.kwargs["filters"],
			{"leave_start_date": ["<=", today], "resumption_date": [">", today], "status": "Submitted"},
		)
		get_doc.assert_called_once_with("Leave Handover", "LH-1")
		get_doc.return_value.action_handover.assert_called_once()
		self.assertEqual(result["transferred_handovers"], ["LH-1"])
