# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Update HelpDesk Assignment process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, today

SCRIPTS = {
	"Assign Generic HelpDesk User": """# Assigns each leave found to the HelpDesk users. The assignment sends its own notification.
from frappe.desk.form.assign_to import add

assigned = 0
for leave in task_data.get("due_leaves") or []:
	try:
		add(
			{
				"assign_to": task_data.get("helpdesk_users") or [],
				"doctype": "Leave Application",
				"name": leave["name"],
				"date": leave["resumption_date"],
				"description": _("Returning shift worker {0} resumes on {1}. Please prepare the required systems/access before their return.").format(
					frappe.bold(leave["employee_name"]), frappe.utils.formatdate(leave["resumption_date"])
				),
			}
		)
		assigned += 1
	except Exception:
		frappe.log_error(title="HelpDesk assignment failed", reference_doctype="Leave Application", reference_name=leave["name"])
result["assigned_count"] = assigned
""",
	"Query Leave Apps Due In 7 Days": """# Approved leave of shift workers who resume within 7 days and were never assigned to the HelpDesk user.
# Leave approved inside the 7 days, or missed on a day the job did not run, is picked up the next morning.
LEAVE_TYPES = ["Annual Leave", "Leave Without Pay"]
DAYS_BEFORE = 7

# The HelpDesk users are the addresses in HR Settings that belong to an active user.
if frappe.db.exists("DocType", "Helpdesk Notification Email"):
	emails = frappe.get_all(
		"Helpdesk Notification Email",
		filters={"parenttype": "HR Settings", "parentfield": "helpdesk_notification_emails"},
		pluck="email_id",
	)
else:
	emails = [frappe.db.get_single_value("HR Settings", "helpdesk_email")]
users = frappe.get_all("User", filters={"name": ["in", [e for e in emails if e] or [""]], "enabled": 1}, pluck="name")

today = frappe.utils.getdate()
Leave = frappe.qb.DocType("Leave Application")
Employee = frappe.qb.DocType("Employee")
leaves = (
	frappe.qb.from_(Leave)
	.join(Employee)
	.on(Leave.employee == Employee.name)
	.select(Leave.name, Leave.employee_name, Leave.resumption_date)
	.where(Leave.docstatus == 1)
	.where(Leave.status == "Approved")
	.where(Leave.leave_type.isin(LEAVE_TYPES))
	.where(Leave.resumption_date[today : frappe.utils.add_days(today, DAYS_BEFORE)])
	.where(Employee.shift_working == 1)
).run(as_dict=True)
assigned = set(
	frappe.get_all(
		"ToDo",
		filters={"reference_type": "Leave Application", "reference_name": ["in", [d.name for d in leaves] or [""]], "allocated_to": ["in", users or [""]]},
		pluck="reference_name",
	)
)
result["helpdesk_users"] = users
result["due_leaves"] = [
	{"name": d.name, "employee_name": d.employee_name, "resumption_date": str(d.resumption_date)}
	for d in leaves
	if users and d.name not in assigned
]
""",
	"Query Leave Apps Past Resumption": """# Open HelpDesk assignments whose leave is over (or no longer approved), and who of them is still not back.
STILL_AWAY = ["Vacation", "Not Returned from Leave"]
users = task_data.get("helpdesk_users") or []
today = frappe.utils.getdate()

todos = frappe.get_all(
	"ToDo",
	filters={"reference_type": "Leave Application", "status": "Open", "allocated_to": ["in", users or [""]]},
	fields=["reference_name", "allocated_to", "date"],
)
leaves = {
	d.name: d
	for d in frappe.get_all(
		"Leave Application",
		filters={"name": ["in", [t.reference_name for t in todos] or [""]]},
		fields=["name", "employee", "employee_name", "resumption_date", "status", "docstatus"],
	)
}
unassign, reassign = [], []
for todo in todos:
	leave = leaves.get(todo.reference_name)
	if not leave:
		continue
	approved = leave.docstatus == 1 and leave.status == "Approved"
	if approved and (not leave.resumption_date or leave.resumption_date >= today):
		continue
	away = approved and frappe.db.get_value("Employee", leave.employee, "status") in STILL_AWAY
	if away and todo.date and todo.date > leave.resumption_date:
		continue  # already re-assigned once; stays open until the person is back
	row = {"name": leave.name, "user": todo.allocated_to, "employee_name": leave.employee_name}
	unassign.append(row)
	if away:
		reassign.append({**row, "resumption_date": str(leave.resumption_date)})

result["past_leaves"] = unassign
result["not_returned"] = reassign
""",
	"Re-assign Generic HelpDesk User": """# A new assignment, dated today, for people whose leave is over but who are still not back.
from frappe.desk.form.assign_to import add

reassigned = 0
for leave in task_data.get("not_returned") or []:
	try:
		add(
			{
				"assign_to": [leave["user"]],
				"doctype": "Leave Application",
				"name": leave["name"],
				"date": frappe.utils.nowdate(),
				"description": _("{0} was due back on {1} and has not returned. Please keep their systems/access on hold until they do.").format(
					frappe.bold(leave["employee_name"]), frappe.utils.formatdate(leave["resumption_date"])
				),
			}
		)
		reassigned += 1
	except Exception:
		frappe.log_error(title="HelpDesk re-assignment failed", reference_doctype="Leave Application", reference_name=leave["name"])
result["reassigned_count"] = reassigned
""",
	"Unassign Generic HelpDesk User": """# Takes the HelpDesk users off leave that is over or no longer approved.
from frappe.desk.form.assign_to import remove

unassigned = 0
for leave in task_data.get("past_leaves") or []:
	try:
		remove("Leave Application", leave["name"], leave["user"])
		unassigned += 1
	except Exception:
		frappe.log_error(title="HelpDesk unassignment failed", reference_doctype="Leave Application", reference_name=leave["name"])
result["unassigned_count"] = unassigned
""",
}
LEAVE = "Leave Application"
DUE, PAST = "Query Leave Apps Due In 7 Days", "Query Leave Apps Past Resumption"
ASSIGN, UNASSIGN = "Assign Generic HelpDesk User", "Unassign Generic HelpDesk User"
REASSIGN = "Re-assign Generic HelpDesk User"


def run(script_name, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"_": frappe._,
		"doc": None,
		"task_data": task_data,
		"result": result,
		"context_doctype": "",
		"context_docname": "",
		"bpmn_id": "test",
	}
	exec(SCRIPTS[script_name], namespace)
	return result


def make_user(prefix, enabled=1):
	email = f"{prefix}-{frappe.generate_hash(length=8)}@example.com"
	frappe.get_doc(
		{"doctype": "User", "name": email, "email": email, "first_name": prefix, "enabled": enabled, "user_type": "System User"}
	).db_insert()
	return email


def set_helpdesk(email):
	"""Put one address where the script reads it: the HR Settings table, or the single field without it."""
	if not frappe.db.exists("DocType", "Helpdesk Notification Email"):
		frappe.db.set_single_value("HR Settings", "helpdesk_email", email)
		return
	frappe.db.delete("Helpdesk Notification Email", {"parenttype": "HR Settings"})
	frappe.get_doc(
		{
			"doctype": "Helpdesk Notification Email",
			"parenttype": "HR Settings",
			"parent": "HR Settings",
			"parentfield": "helpdesk_notification_emails",
			"idx": 1,
			"email_id": email,
		}
	).db_insert()


def make_leave(resumes_in, leave_type="Annual Leave", status="Approved", docstatus=1, shift_working=1, employee_status="Vacation"):
	"""A bare leave of a bare employee: only the fields the scripts read."""
	name = f"TEST-HD-{frappe.generate_hash(length=10)}"
	frappe.get_doc(
		{"doctype": "Employee", "name": name, "employee": name, "employee_name": name, "status": employee_status, "shift_working": shift_working}
	).db_insert()
	frappe.get_doc(
		{
			"doctype": LEAVE,
			"name": name,
			"employee": name,
			"employee_name": name,
			"leave_type": leave_type,
			"status": status,
			"docstatus": docstatus,
			"from_date": add_days(today(), resumes_in - 10),
			"to_date": add_days(today(), resumes_in - 1),
			"resumption_date": add_days(today(), resumes_in),
		}
	).db_insert()
	return name


def todos(leave, status="Open"):
	return frappe.get_all(
		"ToDo",
		filters={"reference_type": LEAVE, "reference_name": leave, "status": status},
		fields=["allocated_to", "date"],
		order_by="allocated_to asc",
	)


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class HelpdeskTestCase(FrappeTestCase):
	def setUp(self):
		self.user = make_user("helpdesk")
		set_helpdesk(self.user)

	def assign(self, leave, date):
		"""An open assignment of the HelpDesk user."""
		frappe.get_doc(
			{
				"doctype": "ToDo",
				"name": frappe.generate_hash(length=10),
				"allocated_to": self.user,
				"reference_type": LEAVE,
				"reference_name": leave,
				"status": "Open",
				"date": date,
				"description": "test",
			}
		).db_insert()


class TestQueryDue(HelpdeskTestCase):
	def due(self):
		result = run(DUE)
		return result, {row["name"] for row in result["due_leaves"]}

	def test_only_leave_resuming_within_7_days_is_found(self):
		found = {make_leave(7), make_leave(1), make_leave(0), make_leave(5, "Leave Without Pay")}
		left_out = {
			make_leave(8),
			make_leave(-1),
			make_leave(5, status="Rejected"),
			make_leave(5, docstatus=2),
			make_leave(5, "Sick Leave"),
			make_leave(5, shift_working=0),
		}
		result, names = self.due()
		self.assertTrue(found <= names)
		self.assertFalse(left_out & names)
		self.assertEqual(result["helpdesk_users"], [self.user])

	def test_leave_assigned_before_is_not_found_again(self):
		leave = make_leave(5)
		self.assign(leave, add_days(today(), 5))
		self.assertNotIn(leave, self.due()[1])
		frappe.db.set_value("ToDo", {"reference_name": leave}, "status", "Closed")
		self.assertNotIn(leave, self.due()[1])

	def test_a_disabled_helpdesk_user_gets_nothing(self):
		make_leave(5)
		set_helpdesk(make_user("disabled", enabled=0))
		result, names = self.due()
		self.assertEqual((result["helpdesk_users"], names), ([], set()))


class TestAssign(HelpdeskTestCase):
	def rows(self, *leaves):
		return [{"name": n, "employee_name": n, "resumption_date": add_days(today(), 7)} for n in leaves]

	def test_every_user_gets_one_todo_due_on_the_resumption_date(self):
		users, leave = sorted([self.user, make_user("second")]), make_leave(7)
		for _run in range(2):
			run(ASSIGN, helpdesk_users=users, due_leaves=self.rows(leave))
		self.assertEqual([(d.allocated_to, d.date) for d in todos(leave)], [(u, getdate(add_days(today(), 7))) for u in users])

	def test_one_failed_assignment_is_logged_and_the_others_go_on(self):
		leave = make_leave(7)
		with patch("frappe.log_error") as log_error:
			result = run(ASSIGN, helpdesk_users=[self.user], due_leaves=self.rows("NO-SUCH-LEAVE", leave))
		log_error.assert_called_once()
		self.assertEqual(result["assigned_count"], 1)
		self.assertEqual(len(todos(leave)), 1)


class TestPastResumption(HelpdeskTestCase):
	def run_past(self):
		"""The last three steps of the map, in order."""
		found = run(PAST, helpdesk_users=[self.user])
		run(UNASSIGN, **found)
		run(REASSIGN, **found)
		return found

	def test_over_cancelled_and_rejected_leave_is_unassigned(self):
		today_ = make_leave(0)
		over = make_leave(-1, employee_status="Active")
		cancelled, rejected = make_leave(5, docstatus=2), make_leave(5, status="Rejected")
		for leave, days in ((today_, 0), (over, -1), (cancelled, 5), (rejected, 5)):
			self.assign(leave, add_days(today(), days))

		found = self.run_past()

		self.assertEqual({row["name"] for row in found["past_leaves"]}, {over, cancelled, rejected})
		self.assertEqual(found["not_returned"], [])
		self.assertEqual(len(todos(today_)), 1)
		for leave in (over, cancelled, rejected):
			self.assertEqual(todos(leave), [], leave)

	def test_who_is_not_back_is_reassigned_once(self):
		away = make_leave(-1, employee_status="Not Returned from Leave")
		self.assign(away, add_days(today(), -1))

		self.run_past()
		self.assertEqual([(d.allocated_to, d.date) for d in todos(away)], [(self.user, getdate(today()))])

		self.assertEqual(self.run_past()["past_leaves"], [])
		self.assertEqual(len(todos(away)), 1)

		frappe.db.set_value("Employee", away, "status", "Active")
		self.run_past()
		self.assertEqual(todos(away), [])
