# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""The Resumption Confirmation Details block, and who HelpDesk is reminded about.

The reminder runs as the Processa script task "Select Returning Shift Workers On Leave".
Its body is mirrored here; test_site_script_matches_this_file catches a drifted site copy.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

# The leave types the resumption block is shown for.
RESUMPTION_LEAVE_TYPES = ("Annual Leave", "Leave Without Pay")

# The order the BA site has, top to bottom.
RESUMPTION_FIELD_ORDER = (
	"resumption_confirmation_details",
	"custom_could_the_employee_be_reached",
	"custom_action",
	"custom_reason_employee_not_reached",
	"custom_will_the_employee_return",
	"outcome",
	"custom_does_the_employee_need_additional_time_to_resume",
	"return_ticket_submitted",
	"actual_return_date",
	"column_break_resumption_details",
	"attach_return_ticket",
)


class TestTheResumptionBlock(FrappeTestCase):
	"""Asserted through get_meta, which is what the form renders from - so a Customize
	Form override of any of these fails here too."""

	def setUp(self):
		self.meta = frappe.get_meta("Leave Application")

	def test_the_fields_are_in_the_order_the_ba_site_has(self):
		fieldnames = [f.fieldname for f in self.meta.fields]
		positions = [fieldnames.index(name) for name in RESUMPTION_FIELD_ORDER]

		self.assertEqual(positions, sorted(positions), msg=str(RESUMPTION_FIELD_ORDER))

	def test_the_additional_time_question_comes_before_the_return_date_it_governs(self):
		fieldnames = [f.fieldname for f in self.meta.fields]

		self.assertLess(
			fieldnames.index("custom_does_the_employee_need_additional_time_to_resume"),
			fieldnames.index("actual_return_date"),
		)

	def test_the_section_is_only_for_shift_working_employees(self):
		depends_on = self.meta.get_field("resumption_confirmation_details").depends_on

		self.assertIn("doc.custom_shift_working", depends_on)
		# And still only for an approved Annual Leave or Leave Without Pay.
		self.assertIn("doc.workflow_state=='Approved'", depends_on)
		for leave_type in RESUMPTION_LEAVE_TYPES:
			self.assertIn(leave_type, depends_on)

	def test_a_return_date_is_not_demanded_while_more_time_is_being_asked_for(self):
		mandatory = self.meta.get_field("actual_return_date").mandatory_depends_on

		self.assertIn("doc.custom_will_the_employee_return == 'Yes'", mandatory)
		self.assertIn(
			"doc.custom_does_the_employee_need_additional_time_to_resume != 'Yes'", mandatory
		)

	def test_the_condition_reads_as_python_and_as_javascript(self):
		"""depends_on runs in the browser; the same string is also evaluated server-side
		for a mandatory check, so it has to be valid in both."""
		mandatory = self.meta.get_field("actual_return_date").mandatory_depends_on
		expression = mandatory.replace("eval:", "").replace("&&", "and").replace("||", "or")

		doc = frappe._dict(
			custom_will_the_employee_return="Yes",
			custom_does_the_employee_need_additional_time_to_resume="Yes",
		)
		self.assertFalse(frappe.safe_eval(expression, None, {"doc": doc}))

		doc.custom_does_the_employee_need_additional_time_to_resume = "No"
		self.assertTrue(frappe.safe_eval(expression, None, {"doc": doc}))


SELECT_SCRIPT = "Select Returning Shift Workers On Leave"
SELECT_SCRIPT_BODY = """# Daily at 08:00: shift-working employees whose submitted Annual Leave or Leave Without Pay (workflow
# state Approved) ends in 6 days, and the HelpDesk addresses to tell.
# Recipients: the HR Settings "Helpdesk Notification Emails" table (prod); a site without that table
# uses the single HR Settings "Helpdesk Email" field (staging code today).
if frappe.db.exists("DocType", "Helpdesk Notification Email"):
	recipients = frappe.get_all(
		"Helpdesk Notification Email",
		filters={"parenttype": "HR Settings", "parentfield": "helpdesk_notification_emails"},
		pluck="email_id",
		order_by="idx asc",
	)
else:
	helpdesk_email = frappe.db.get_single_value("HR Settings", "helpdesk_email")
	recipients = [helpdesk_email] if helpdesk_email else []

to_date = frappe.utils.add_days(frappe.utils.getdate(), 6)
LeaveApplication = frappe.qb.DocType("Leave Application")
Employee = frappe.qb.DocType("Employee")
employees_on_leave = (
	frappe.qb.from_(LeaveApplication)
	.join(Employee)
	.on(LeaveApplication.employee == Employee.name)
	.select(
		LeaveApplication.employee,
		LeaveApplication.employee_name,
		LeaveApplication.from_date,
		LeaveApplication.to_date,
		LeaveApplication.leave_type,
		Employee.designation,
		Employee.department,
	)
	.where(
		(LeaveApplication.docstatus == 1)
		& (LeaveApplication.workflow_state == "Approved")
		& (LeaveApplication.leave_type.isin(["Annual Leave", "Leave Without Pay"]))
		& (LeaveApplication.to_date == to_date)
		& (Employee.shift_working == 1)
	)
).run(as_dict=True)

result["recipients"] = [email for email in recipients if email]
result["recipients_count"] = len(result["recipients"])
result["returning_workers"] = [
	{key: (str(value) if value is not None else "") for key, value in row.items()} for row in employees_on_leave
]
result["returning_count"] = len(employees_on_leave)
"""


def run_select_script():
	"""Run the script the way the BPMN engine does and return its result."""
	result = {}
	exec(SELECT_SCRIPT_BODY, {"frappe": frappe, "doc": None, "task_data": {}, "result": result})
	return result


class TestWhoHelpdeskIsRemindedAbout(FrappeTestCase):
	"""Approved Annual Leave or Leave Without Pay, ending in 6 days, shift working."""

	def setUp(self):
		frappe.db.delete("Leave Application", {"name": ["like", "LA-RESUMPTION-TEST-%"]})
		self.employee = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name", limit=1)[0]
		frappe.db.set_value("Employee", self.employee, "shift_working", 1, update_modified=False)

	def make_leave(self, name, leave_type="Annual Leave", ends_in=6, docstatus=1, workflow_state="Approved"):
		leave = frappe.new_doc("Leave Application")
		leave.name = name
		leave.update({
			"employee": self.employee,
			"leave_type": leave_type,
			"from_date": add_days(today(), ends_in - 2),
			"to_date": add_days(today(), ends_in),
			"posting_date": today(),
			"status": "Approved" if docstatus else "Open",
			"workflow_state": workflow_state,
			"docstatus": docstatus,
			"company": frappe.defaults.get_global_default("company"),
		})
		leave.db_insert()

	def reported(self):
		return [row["employee"] for row in run_select_script()["returning_workers"]]

	def test_site_script_matches_this_file(self):
		saved = frappe.db.get_value("Server Script", SELECT_SCRIPT, "script")
		if saved is None:
			self.skipTest("script not on this site")
		self.assertEqual(saved.strip(), SELECT_SCRIPT_BODY.strip())

	def test_a_leave_ending_in_six_days_is_reported_for_either_type(self):
		for index, leave_type in enumerate(("Annual Leave", "Leave Without Pay")):
			with self.subTest(leave_type=leave_type):
				frappe.db.delete("Leave Application", {"name": ["like", "LA-RESUMPTION-TEST-%"]})
				self.make_leave(f"LA-RESUMPTION-TEST-{index}", leave_type=leave_type)
				self.assertIn(self.employee, self.reported())

	def test_a_leave_ending_on_another_day_is_not_reported(self):
		self.make_leave("LA-RESUMPTION-TEST-1", ends_in=3)
		self.assertNotIn(self.employee, self.reported())

	def test_another_leave_type_is_not_reported(self):
		self.make_leave("LA-RESUMPTION-TEST-1", leave_type="Sick Leave")
		self.assertNotIn(self.employee, self.reported())

	def test_a_draft_leave_is_not_reported(self):
		self.make_leave("LA-RESUMPTION-TEST-1", docstatus=0, workflow_state="Open")
		self.assertNotIn(self.employee, self.reported())

	def test_an_employee_who_is_not_shift_working_is_not_reported(self):
		self.make_leave("LA-RESUMPTION-TEST-1")
		frappe.db.set_value("Employee", self.employee, "shift_working", 0, update_modified=False)
		self.assertNotIn(self.employee, self.reported())

	def test_recipients_come_from_the_table_when_it_exists(self):
		if not frappe.db.exists("DocType", "Helpdesk Notification Email"):
			self.skipTest("no Helpdesk Notification Email doctype on this site")
		frappe.db.delete("Helpdesk Notification Email", {"parenttype": "HR Settings"})
		row = frappe.new_doc("Helpdesk Notification Email")
		row.update({
			"parent": "HR Settings",
			"parenttype": "HR Settings",
			"parentfield": "helpdesk_notification_emails",
			"email_id": "helpdesk-table@example.com",
			"idx": 1,
		})
		row.db_insert()
		self.assertEqual(run_select_script()["recipients"], ["helpdesk-table@example.com"])

	def test_recipients_fall_back_to_helpdesk_email_without_the_table(self):
		if not frappe.get_meta("HR Settings").has_field("helpdesk_email"):
			self.skipTest("no helpdesk_email field on HR Settings")
		frappe.db.set_single_value("HR Settings", "helpdesk_email", "helpdesk@example.com")
		exists = frappe.db.exists

		def no_table(doctype, *args, **kwargs):
			if doctype == "DocType" and args[:1] == ("Helpdesk Notification Email",):
				return None
			return exists(doctype, *args, **kwargs)

		with patch.object(frappe.db, "exists", side_effect=no_table):
			result = run_select_script()
		self.assertEqual(result["recipients"], ["helpdesk@example.com"])
		self.assertEqual(result["recipients_count"], 1)
