# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Employee Resignation process runs.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.employee_resignation import employee_resignation
from one_fm.one_fm.doctype.employee_resignation.employee_resignation import RESIGNATION_RULES
from one_fm.one_fm.processa_rules import site_rules as real_site_rules

SCRIPTS = {
	"Resignation — Rules": '''# Resignation rules the process owner may change. Every save runs them through the controller
# (one_fm.one_fm.processa_rules.site_rules); in the map this step only reports the route the save set.
# Ported from employee_resignation.py: NOTICE_PERIOD_DAYS and set_fixed_dates, set_allocations
# (shift_category), classify_t4_route, validate_step_remarks and the replacement check in validate.

# Relieving Date is always this many days after the Resignation Initiation Date.
NOTICE_PERIOD_DAYS = 90


def relieving_date(initiation_date):
	return frappe.utils.add_days(initiation_date, NOTICE_PERIOD_DAYS)


def shift_category(project_allocation, shift_working):
	"""Operations or T4 for a shift worker, None for corporate. T4 is told apart by its project name."""
	if not shift_working:
		return None
	return "T4" if project_allocation and "t4" in project_allocation.lower() else "Operations"


def t4_route(category, designation):
	"""Which T4 sub-team reviews the resignation, by a keyword in the Designation."""
	if category != "T4":
		return None
	designation = (designation or "").lower()
	if "security" in designation:
		return "Security"
	if "janitor" in designation or "clean" in designation:
		return "Janitorial"
	return "Passenger-Customer Service"


# Remarks every review stage must record before the resignation leaves that stage.
STEP_REMARK_FIELDS = ("negotiation_remarks", "performance_remarks", "complaints_remarks")

# Details a "Replacement Required: Yes" needs at Pending Project Manager and Approved. They feed the PMR.
REPLACEMENT_DETAIL_FIELDS = (
	("replacement_nationality", "Replacement Nationality"),
	("replacement_gender", "Replacement Gender"),
	("replacement_salary", "Replacement Salary"),
)


if bpmn_id:
	result["shift_category"] = shift_category(doc.project_allocation, doc.shift_working)
	result["t4_route"] = t4_route(result["shift_category"], doc.designation)
''',
	"Resignation — Create PMR": '''# Runs after "Set State: Approved" on the Project Manager path when Replacement Required is Yes.
# Runs as the Project Manager who approved, so that user owns the new PMR, as with on_submit today.
# Ported from the controller's create_pmr and notify_pmr_owner_for_review.
# Retry-safe: a PMR already linked to this resignation is reused, not created again.
from frappe.desk.form.assign_to import add as assign_to
from one_fm.processor import sendemail

_ = frappe._
doc = frappe.get_doc(context_doctype, context_docname)

pmr_name = frappe.db.get_value("Project Manpower Request", {"employee_resignation": doc.name}, "name")
if not pmr_name:
	pmr = frappe.new_doc("Project Manpower Request")
	pmr.reason = "Exit"
	pmr.employee_resignation = doc.name
	pmr.priority = doc.replacement_priority
	pmr.count = 1
	pmr.employment_type = doc.employment_type
	pmr.designation = doc.designation
	pmr.department = doc.department
	pmr.ojt_days = doc.ojt_days
	pmr.project_allocation = doc.project_allocation
	pmr.site_allocation = doc.site_allocation
	pmr.shift_allocation = doc.shift_allocation
	pmr.operations_role_allocation = doc.operations_role_allocation
	pmr.gender = doc.replacement_gender
	pmr.nationality = doc.replacement_nationality
	pmr.salary = doc.replacement_salary
	pmr.deployment_date = doc.relieving_date
	pmr.workflow_state = "Draft"
	pmr.insert()
	pmr_name = pmr.name
	frappe.db.set_value("Project Manpower Request", pmr_name, "workflow_state", "Draft")

# Backlink so the PMR's Connections panel shows this resignation.
frappe.db.set_value("Employee Resignation", doc.name, "project_manpower_request", pmr_name)

# Whoever raised it reviews the Draft and submits it to the recruiter:
# the T4 Admin on the T4 path, otherwise the Project Manager.
owner = doc.t4_admin or doc.project_manager
if owner:
	assign_to({
		"assign_to": [owner],
		"doctype": "Project Manpower Request",
		"name": pmr_name,
		"description": _("Replacement approved for {0} -- please review this draft Project Manpower Request and submit it to the recruiter.").format(doc.name),
	})
	sendemail(
		recipients=[owner],
		subject=_("Action Required: Submit PMR {0} to Recruiter").format(pmr_name),
		message=_("A replacement Project Manpower Request <b>{0}</b> was auto-created for <b>{1}</b>. Please review it and submit it to the recruiter.").format(pmr_name, doc.name),
		reference_doctype="Project Manpower Request",
		reference_name=pmr_name,
	)

result["project_manpower_request"] = pmr_name
''',
	"Notify Resignation Approved": '''# Runs right after "Set State: Approved" (the submit). Tells the approvers, the owner, every Offboarding
# Officer and the employee that the resignation is approved, with the day to visit HR, and pushes the
# approval to the employee's app. Ported from the controller's on_update (send_approval_notification
# and notify_employee_app). A Retry sends the email and the push again.
from frappe.utils.user import get_users_with_role
from one_fm.processor import sendemail
from one_fm.utils import send_push_notification
from one_fm.one_fm.doctype.employee_resignation.employee_resignation import get_hr_visit_date

_ = frappe._
doc = frappe.get_doc(context_doctype, context_docname)

recipients = set()
for field in ("supervisor", "t4_admin", "cleaning_head_supervisor", "security_manager", "project_manager", "owner"):
	if doc.get(field):
		recipients.add(doc.get(field))
for user in get_users_with_role("Offboarding Officer"):
	recipients.add(user)

subject = _("Employee Resignation Approved: {0}").format(doc.name)
message = _("The employee resignation {0} has been fully approved and is now ready for offboarding processing.").format(doc.name)

if doc.employee:
	employee_name, user_id = frappe.db.get_value("Employee", doc.employee, ["employee_name", "user_id"]) or (None, None)
	message += "<br><br>" + _("Employee:") + " " + (employee_name or doc.employee)
	if user_id:
		recipients.add(user_id)

if doc.relieving_date:
	message += "<br>" + _("<b>Approved Relieving Date:</b> {0}").format(frappe.utils.formatdate(doc.relieving_date))
	hr_visit_date = get_hr_visit_date(doc.relieving_date)
	message += "<br>" + _("<b>Please visit HR on:</b> {0}, {1}").format(
		_(hr_visit_date.strftime("%A")), frappe.utils.formatdate(hr_visit_date)
	)

if recipients:
	sendemail(
		recipients=list(recipients),
		subject=subject,
		message=message,
		reference_doctype=doc.doctype,
		reference_name=doc.name,
	)

if doc.employee:
	send_push_notification(doc.employee, _("Resignation Approved"), _("Your resignation has been approved."), data={
		"type": "resignation_update",
		"resignation": doc.name,
		"workflow_state": doc.get("workflow_state"),
		"url": "/resignation",
	})

result["approval_notified"] = 1
''',
}


def mirror_rules(script_name):
	"""site_rules for the mirrored scripts: their functions and constants, without the map step."""
	if script_name not in SCRIPTS:
		return real_site_rules(script_name)
	namespace = {"frappe": frappe, "doc": frappe._dict(), "task_data": {}, "result": {}, "bpmn_id": ""}
	exec(SCRIPTS[script_name], namespace)
	return namespace


def start_mirror_rules():
	"""Serve "Resignation — Rules" from this file, so controller tests do not need the site script."""
	patcher = patch("one_fm.one_fm.processa_rules.site_rules", side_effect=mirror_rules)
	patcher.start()
	return patcher


def run(script_name, docname):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": frappe.get_doc("Employee Resignation", docname),
		"task_data": {},
		"result": result,
		"context_doctype": "Employee Resignation",
		"context_docname": docname,
		"bpmn_id": "test",
	}
	exec(SCRIPTS[script_name], namespace)
	return result


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestResignationRules(FrappeTestCase):
	def setUp(self):
		self.rules = mirror_rules(RESIGNATION_RULES)

	def test_relieving_date_is_the_notice_period_after_initiation(self):
		self.assertEqual(str(self.rules["relieving_date"]("2026-01-01")), "2026-04-01")

	def test_shift_category(self):
		self.assertIsNone(self.rules["shift_category"]("T4 Airport", 0))
		self.assertEqual(self.rules["shift_category"]("T4 Airport", 1), "T4")
		self.assertEqual(self.rules["shift_category"]("Al-Babtain", 1), "Operations")

	def test_t4_route_keywords(self):
		t4_route = self.rules["t4_route"]
		self.assertEqual(t4_route("T4", "Security Guard"), "Security")
		self.assertEqual(t4_route("T4", "Janitor"), "Janitorial")
		self.assertEqual(t4_route("T4", "Cleaner Supervisor"), "Janitorial")
		self.assertEqual(t4_route("T4", "Customer Service Agent"), "Passenger-Customer Service")
		self.assertIsNone(t4_route("Operations", "Security Guard"))

	def test_map_step_reports_the_route(self):
		result = {}
		doc = frappe._dict(project_allocation="T4 Airport", shift_working=1, designation="Security Guard")
		exec(SCRIPTS[RESIGNATION_RULES], {"frappe": frappe, "doc": doc, "result": result, "bpmn_id": "x"})
		self.assertEqual(result, {"shift_category": "T4", "t4_route": "Security"})

	def test_save_without_the_site_script_throws(self):
		with patch("one_fm.one_fm.processa_rules.site_rules", return_value=None):
			with self.assertRaisesRegex(frappe.ValidationError, "is missing"):
				employee_resignation.resignation_rules()


class TestResignationScripts(FrappeTestCase):
	def setUp(self):
		self.addCleanup(start_mirror_rules().stop)
		from one_fm.one_fm.doctype.employee_resignation.test_employee_resignation import TestEmployeeResignation

		self.helpers = TestEmployeeResignation()

	def make_resignation(self, suffix, **values):
		project = "TEST-RSGN-T4-PMR-PROJECT"
		if not frappe.db.exists("Project", project):
			frappe.get_doc({"doctype": "Project", "project_name": project, "expected_start_date": "2026-01-01"}).insert()
		employee = self.helpers._make_employee(suffix, project=project)
		frappe.db.set_value("Employee", employee, "designation", "Passenger Service Coordinator")
		doc = self.helpers._make_resignation(employee)
		doc.update(values)
		doc.insert()
		return doc

	def test_status_follows_the_state(self):
		doc = self.make_resignation("STATUS-EMP")
		self.assertEqual(doc.status, "Pending")
		doc.workflow_state = "Withdrawn"
		doc.save()
		self.assertEqual(doc.status, "Withdrawn")

	def test_create_pmr_assigns_the_t4_admin_once(self):
		t4_admin = self.helpers._make_user("test-rsgn-t4admin@example.com", "T4 Admin")
		doc = self.make_resignation("T4-PMR-EMP", t4_admin=t4_admin, replacement_priority="Medium")
		with patch("one_fm.processor.sendemail") as sendemail:
			first = run("Resignation — Create PMR", doc.name)["project_manpower_request"]
			second = run("Resignation — Create PMR", doc.name)["project_manpower_request"]
		self.assertEqual(first, second)
		self.assertEqual(frappe.db.count("Project Manpower Request", {"employee_resignation": doc.name}), 1)
		self.assertEqual(frappe.db.get_value("Project Manpower Request", first, "workflow_state"), "Draft")
		self.assertEqual(frappe.db.get_value("Employee Resignation", doc.name, "project_manpower_request"), first)
		self.assertTrue(frappe.db.exists(
			"ToDo", {"reference_type": "Project Manpower Request", "reference_name": first, "allocated_to": t4_admin}
		))
		self.assertEqual(sendemail.call_args.kwargs["recipients"], [t4_admin])

	def test_notify_approved_mails_everyone_and_pushes_to_the_app(self):
		doc = self.make_resignation("NOTIFY-EMP")
		with patch("one_fm.processor.sendemail") as sendemail, \
				patch("one_fm.utils.send_push_notification") as push, \
				patch("frappe.utils.user.get_users_with_role", return_value=["offboarding@example.com"]):
			run("Notify Resignation Approved", doc.name)
		mail = sendemail.call_args.kwargs
		self.assertIn("offboarding@example.com", mail["recipients"])
		self.assertIn(doc.owner, mail["recipients"])
		self.assertIn("Please visit HR on", mail["message"])
		data = push.call_args.kwargs["data"]
		self.assertEqual(data["url"], "/resignation")
		self.assertEqual(data["type"], "resignation_update")
		self.assertEqual(data["resignation"], doc.name)
