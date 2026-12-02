# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Initiate End Leave process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, now_datetime

SCRIPTS = {
	"Select Leaves Ended Yesterday": """# The submitted, Approved leaves that ended yesterday, of a Leave Type with "Update Employee Status to
# Vacation" ticked, whose employee is still on Vacation. has_assignment marks the leaves with a reliever
# and a Reliever Assignment to reverse.
yesterday = frappe.utils.add_days(frappe.utils.getdate(), -1)
leave_types = frappe.get_all(
	"Leave Type", filters={"custom_update_employee_status_to_vacation": 1}, pluck="name"
)
leaves = frappe.get_all(
	"Leave Application",
	filters={
		"status": "Approved",
		"docstatus": 1,
		"to_date": yesterday,
		"leave_type": ["in", leave_types or [""]],
	},
	fields=["name", "employee", "custom_reliever_", "employee.status as employee_status"],
)

ended = []
for leave in leaves:
	if leave.employee_status != "Vacation":
		continue
	ended.append({
		"name": leave.name,
		"employee": leave.employee,
		"has_assignment": bool(
			leave.custom_reliever_
			and frappe.db.exists("Reliever Assignment", {"leave_application": leave.name})
		),
	})

result["leaves_ended"] = ended
result["leaves_ended_count"] = len(ended)
result["reassign_count"] = len([leave for leave in ended if leave["has_assignment"]])
""",
	"Set Status Active": """# Set each employee whose leave ended yesterday back to Active. A direct write, as today: the Employee
# controller does not run.
count = 0
for leave in task_data.get("leaves_ended") or []:
	try:
		frappe.db.set_value("Employee", leave["employee"], "status", "Active")
		count += 1
	except Exception:
		frappe.log_error(message=frappe.get_traceback(), title="Error occurred while trying to reassign duties")

result["set_to_active"] = count
""",
	"Return Reliever Tasks": """# Hand back the Processa tasks a reliever is holding for each returning employee.
from one_fm.utils import return_bpmn_tasks_from_reliever

for leave in task_data.get("leaves_ended") or []:
	return_bpmn_tasks_from_reliever(leave["employee"])

result["tasks_returned_for"] = [leave["employee"] for leave in task_data.get("leaves_ended") or []]
""",
	"Reassign Responsibilities": """# Reverse the Reliever Assignment of each ended leave: roles, ToDos, reportees, projects, sites,
# process tasks and department approvals go back to the employee, and the assignment is set Reverted.
from one_fm.one_fm.doctype.reliever_assignment.reliever_assignment import reassign_responsibilities

reverted = []
for leave in task_data.get("leaves_ended") or []:
	if not leave.get("has_assignment"):
		continue
	reassign_responsibilities(leave_application=leave["name"])
	reverted.append(leave["name"])

result["reliever_assignments_reverted"] = reverted
""",
	"Update Employee Status After Leave Resumption": """# Daily at 01:00: for each submitted, Approved Annual Leave whose resumption date is today, set the
# employee's status:
# - not shift working: Active;
# - shift working without company accommodation: Not Returned from Leave;
# - shift working with company accommodation: Active if there is an accommodation check-in (type IN)
#   after the leave start date, otherwise Not Returned from Leave.
# Only a status that changes is written, with an Info comment on the Employee.
today = frappe.utils.getdate()
leave_applications = frappe.get_all(
	"Leave Application",
	filters={"resumption_date": today, "status": "Approved", "docstatus": 1, "leave_type": "Annual Leave"},
	fields=["name", "employee", "from_date"],
)

employee_ids = [leave.employee for leave in leave_applications if leave.employee]
employee_map = {}
if employee_ids:
	employee_map = {
		employee.name: employee
		for employee in frappe.get_all(
			"Employee",
			filters={"name": ["in", employee_ids]},
			fields=["name", "shift_working", "one_fm_provide_accommodation_by_company", "status"],
		)
	}

changed = []
for leave in leave_applications:
	try:
		employee = employee_map.get(leave.employee)
		if not employee:
			continue

		if not employee.shift_working:
			new_status = "Active"
		elif not employee.one_fm_provide_accommodation_by_company:
			new_status = "Not Returned from Leave"
		else:
			has_checkin = frappe.db.exists(
				"Accommodation Checkin Checkout",
				{"type": "IN", "employee": employee.name, "checkin_checkout_date_time": [">", leave.from_date]},
			)
			new_status = "Active" if has_checkin else "Not Returned from Leave"

		if employee.status != new_status:
			old_status = employee.status
			frappe.db.set_value("Employee", employee.name, "status", new_status)
			changed.append(employee.name)
			try:
				frappe.get_doc({
					"doctype": "Comment",
					"comment_type": "Info",
					"reference_doctype": "Employee",
					"reference_name": employee.name,
					"content": f"Status changed from {old_status} to {new_status} after leave resumption. Leave Application: {leave.name}",
				}).insert()
			except Exception:
				frappe.log_error(
					message=frappe.get_traceback(),
					title=f"Error creating status update comment for employee {employee.name}",
				)
	except Exception:
		frappe.log_error(message=frappe.get_traceback(), title=f"Error updating status for employee {leave.employee}")

result["status_changed"] = changed
""",
}

REASSIGN = "one_fm.one_fm.doctype.reliever_assignment.reliever_assignment.reassign_responsibilities"


def run(script_name, task_data=None):
	"""Run a script the way the BPMN engine does in a timer run and return its result."""
	result = {}
	exec(SCRIPTS[script_name], {"frappe": frappe, "doc": None, "task_data": task_data or {}, "result": result})
	return result


class TestInitiateEndLeaveProcessaScripts(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete("Leave Application", {"name": ["like", "LA-ENDLEAVE-TEST-%"]})
		frappe.db.delete("Reliever Assignment", {"name": ["like", "RA-ENDLEAVE-TEST-%"]})
		frappe.db.delete("Accommodation Checkin Checkout", {"name": ["like", "ACC-ENDLEAVE-TEST-%"]})
		if not frappe.db.exists("Leave Type", "Annual Leave"):
			self.skipTest("no Annual Leave leave type on this site")
		self.employee = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name", limit=1)[0]
		frappe.db.set_value("Leave Type", "Annual Leave", "custom_update_employee_status_to_vacation", 1)

	def make_leave(self, name="LA-ENDLEAVE-TEST-1", to_date=None, resumption_date=None, **kwargs):
		to_date = to_date or add_days(getdate(), -1)
		leave = frappe.new_doc("Leave Application")
		leave.name = name
		leave.update({
			"employee": self.employee,
			"leave_type": "Annual Leave",
			"from_date": add_days(to_date, -4),
			"to_date": to_date,
			"resumption_date": resumption_date or add_days(to_date, 1),
			"posting_date": getdate(),
			"status": "Approved",
			"docstatus": 1,
			"company": frappe.defaults.get_global_default("company"),
		})
		leave.update(kwargs)
		leave.db_insert()
		return leave

	def set_employee(self, **values):
		frappe.db.set_value("Employee", self.employee, values, update_modified=False)

	def employee_status(self):
		return frappe.db.get_value("Employee", self.employee, "status")

	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)

	# 00:00 map

	def test_a_leave_ended_yesterday_with_the_employee_on_vacation_goes_active(self):
		self.set_employee(status="Vacation")
		self.make_leave()
		selected = run("Select Leaves Ended Yesterday")
		self.assertIn(self.employee, [leave["employee"] for leave in selected["leaves_ended"]])

		run("Set Status Active", selected)
		self.assertEqual(self.employee_status(), "Active")

	def test_an_employee_who_is_not_on_vacation_is_skipped(self):
		self.set_employee(status="Active")
		self.make_leave()
		selected = run("Select Leaves Ended Yesterday")
		self.assertNotIn(self.employee, [leave["employee"] for leave in selected["leaves_ended"]])

	def test_a_leave_type_without_the_vacation_flag_is_skipped(self):
		self.set_employee(status="Vacation")
		frappe.db.set_value("Leave Type", "Annual Leave", "custom_update_employee_status_to_vacation", 0)
		self.make_leave()
		self.assertEqual(run("Select Leaves Ended Yesterday")["leaves_ended"], [])

	def test_a_reliever_with_a_reliever_assignment_is_reverted(self):
		self.set_employee(status="Vacation")
		reliever = frappe.get_all("Employee", filters={"name": ["!=", self.employee]}, pluck="name", limit=1)[0]
		leave = self.make_leave(custom_reliever_=reliever)
		assignment = frappe.new_doc("Reliever Assignment")
		assignment.name = "RA-ENDLEAVE-TEST-1"
		assignment.update({"leave_application": leave.name, "on_leave_employee": self.employee, "reliever": reliever})
		assignment.db_insert()

		selected = run("Select Leaves Ended Yesterday")
		mine = [row for row in selected["leaves_ended"] if row["name"] == leave.name]
		self.assertTrue(mine and mine[0]["has_assignment"])

		with patch(REASSIGN) as reassign:
			result = run("Reassign Responsibilities", {"leaves_ended": mine})
		reassign.assert_called_once_with(leave_application=leave.name)
		self.assertEqual(result["reliever_assignments_reverted"], [leave.name])

	def test_a_leave_without_a_reliever_assignment_is_not_reverted(self):
		self.set_employee(status="Vacation")
		leave = self.make_leave()
		selected = run("Select Leaves Ended Yesterday")
		mine = [row for row in selected["leaves_ended"] if row["name"] == leave.name]
		self.assertTrue(mine and not mine[0]["has_assignment"])

		with patch(REASSIGN) as reassign:
			run("Reassign Responsibilities", {"leaves_ended": mine})
		reassign.assert_not_called()

	def test_reliever_tasks_are_returned_for_each_ended_leave(self):
		with patch("one_fm.utils.return_bpmn_tasks_from_reliever") as return_tasks:
			run("Return Reliever Tasks", {"leaves_ended": [{"employee": self.employee}]})
		return_tasks.assert_called_once_with(self.employee)

	# 01:00 map

	def resume_today(self, from_date=None):
		return self.make_leave(
			to_date=add_days(getdate(), -1),
			resumption_date=getdate(),
			**({"from_date": from_date} if from_date else {}),
		)

	def status_comments(self):
		return frappe.db.count("Comment", {"reference_doctype": "Employee", "reference_name": self.employee, "content": ["like", "%after leave resumption%"]})

	def test_not_shift_working_goes_active(self):
		self.set_employee(status="Vacation", shift_working=0)
		self.resume_today()
		run("Update Employee Status After Leave Resumption")
		self.assertEqual(self.employee_status(), "Active")

	def test_shift_working_without_accommodation_is_not_returned(self):
		self.set_employee(status="Vacation", shift_working=1, one_fm_provide_accommodation_by_company=0)
		self.resume_today()
		run("Update Employee Status After Leave Resumption")
		self.assertEqual(self.employee_status(), "Not Returned from Leave")

	def test_shift_working_with_accommodation_and_no_checkin_is_not_returned(self):
		self.set_employee(status="Vacation", shift_working=1, one_fm_provide_accommodation_by_company=1)
		frappe.db.delete("Accommodation Checkin Checkout", {"employee": self.employee, "type": "IN"})
		self.resume_today()
		run("Update Employee Status After Leave Resumption")
		self.assertEqual(self.employee_status(), "Not Returned from Leave")

	def test_shift_working_with_accommodation_and_a_checkin_goes_active(self):
		self.set_employee(status="Vacation", shift_working=1, one_fm_provide_accommodation_by_company=1)
		leave = self.resume_today()
		checkin = frappe.new_doc("Accommodation Checkin Checkout")
		checkin.name = "ACC-ENDLEAVE-TEST-1"
		checkin.update({"employee": self.employee, "type": "IN", "checkin_checkout_date_time": now_datetime()})
		checkin.db_insert()
		self.assertGreater(getdate(), getdate(leave.from_date))

		run("Update Employee Status After Leave Resumption")
		self.assertEqual(self.employee_status(), "Active")

	def test_a_comment_is_written_only_on_a_change(self):
		self.set_employee(status="Vacation", shift_working=0)
		self.resume_today()
		before = self.status_comments()
		self.assertIn(self.employee, run("Update Employee Status After Leave Resumption")["status_changed"])
		self.assertEqual(self.status_comments(), before + 1)

		self.assertNotIn(self.employee, run("Update Employee Status After Leave Resumption")["status_changed"])
		self.assertEqual(self.status_comments(), before + 1)

	def test_a_leave_resuming_on_another_day_is_left_alone(self):
		self.set_employee(status="Vacation", shift_working=0)
		self.make_leave(to_date=getdate(), resumption_date=add_days(getdate(), 1))
		run("Update Employee Status After Leave Resumption")
		self.assertEqual(self.employee_status(), "Vacation")
