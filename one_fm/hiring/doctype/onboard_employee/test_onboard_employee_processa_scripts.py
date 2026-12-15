# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""Server Scripts the Onboard Employee process runs, and the insert helpers they use.

The scripts live on the site and move with the process export, so their bodies are mirrored
here. test_site_scripts_match_this_file catches a site copy that drifted from this one.
"""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.hiring import utils

SCRIPTS = {
	"Check Onboard Employee Action": """# Gate for the Onboard Employee tasks: the checks the live Workflow conditions and controller throws made.
# Never throws: sets step_valid and a message, and the map loops back to the task.
doc.reload()
act = task_data.get("action")
service_provider = doc.employment_type == "Service Provider"
msg = ""
if act == "Inform Applicant":
	# was inform_applicant: refused only when both are empty
	if not doc.orientation_location and not doc.orientation_on:
		msg = frappe._("To inform applicant, You need to set Location and Orientation On!")
elif act == "Work Contract":
	if service_provider:
		msg = frappe._("A Service Provider has no Work Contract. Use Submit.")
	elif not doc.informed_applicant:
		msg = frappe._("Applicant not Informed !")
	elif not doc.applicant_attended:
		msg = frappe._("Applicant is not Attended !")
elif act == "Submit":
	if not service_provider:
		msg = frappe._("Submit is only for a Service Provider. Use Work Contract.")
	elif not doc.employee:
		msg = frappe._("Create the Employee (Create > Employee) before you submit.")
elif act == "Duty Commencement":
	signed = ["Applicant Signed", "Submitted to Legal", "Send to Authorised Signatory", "Awaiting Employee Received Copy", "Completed"]
	if doc.work_contract_status not in signed and not service_provider:
		msg = frappe._("Work Contract needs to be Signed by Applicant to Create Duty Commencement")
elif act == "Open Bank Account":
	linked = doc.bank_account or frappe.db.get_value("Bank Account", {"onboard_employee": doc.name}, "name")
	if doc.salary_mode != "Bank":
		msg = frappe._("Open Bank Account is only for salary mode Bank. Use Mobile App Enrolment.")
	elif not doc.duty_commencement:
		msg = frappe._("Duty Commencement is not created for the Applicant")
	elif not doc.employee:
		msg = frappe._("Employee is not created for the Applicant")
	elif not linked and not (doc.account_name and doc.bank and doc.iban):
		msg = frappe._("To Create Bank Account, Set Account Name, Bank and IBAN !")
elif act == "Mobile App Enrolment":
	if doc.workflow_state == "Duty Commencement" and doc.salary_mode == "Bank":
		msg = frappe._("Salary mode is Bank. Use Open Bank Account first.")
elif act == "Mark Completed":
	if not service_provider and not frappe.db.get_value("Employee", doc.employee, "enrolled"):
		msg = frappe._("Employee has not yet registered/enrolled in the mobile app")
result["step_valid"] = not msg
result["message"] = msg
""",
	"Create Onboarding Record": """# Creates the record picked on an Onboard Employee task: "Create Employee", "Create Employee ID" or
# "Create ERPNext User" (was the form's Create buttons: create_employee with update_duty_commencement and
# DutyCommencement.auto_checkin_candidate, create_employee_id, create_user_and_permissions).
# Runs as the officer who clicked. Nothing is created when a check fails: the reason is shown and the map
# returns to the same task. Safe to retry: each record is created only once.
#
# Permissions of the acting officer (Onboarding Officer + HR User): Employee create/write (HR User),
# Employee ID create (Onboarding Officer), Duty Commencement write (Onboarding Officer).
# User, Shift Assignment and Employee Checkin need roles an officer does not hold, and version-15 scripts
# cannot use ignore_permissions, so those three inserts go through one_fm.hiring.utils helpers that only
# insert what this script decided.
from one_fm.hiring.utils import (
	make_employee_from_job_offer,
	get_employee_record_exists_for_job_offer_or_job_applicant,
	insert_onboarding_user,
	insert_joining_day_shift_assignment,
	insert_joining_day_checkin,
)
from one_fm.hiring.doctype.onboard_employee.onboard_employee import set_visa_and_pam_details

# ---------------------------------------------------------------------------
# RULES (process owner)
# ---------------------------------------------------------------------------
# Duty Commencement state that allows Create Employee (a Service Provider needs none).
DC_SIGNED = "Applicant Signed and Uploaded"
# Joining-day attendance: on the joining day a Basic Shift Assignment is made, and the employee is
# checked in when the shift has already started.
AUTO_CHECKIN_ON_JOINING_DAY = True
JOINING_DAY_ROSTER_TYPE = "Basic"


def employee_error(oe):
	if oe.employee:
		return frappe._("Employee {0} already exists.").format(oe.employee)
	if not (oe.duty_commencement_status == DC_SIGNED or oe.employment_type == "Service Provider"):
		return frappe._("The Duty Commencement must be signed and uploaded before the Employee is created.")
	if not oe.leave_policy:
		return frappe._("Select Leave Policy before Creating Employee!")
	if not oe.reports_to and not oe.shift_working:
		return frappe._("Select reports to user!")
	if not oe.job_offer:
		return frappe._("The onboarding has no Job Offer.")
	return None


def pam_designation_for(oe):
	# The Visa Request wins; then the Job Applicant, then the ERF.
	return (oe.pam_designation
		or frappe.db.get_value("Job Applicant", oe.job_applicant, "one_fm_pam_designation")
		or frappe.db.get_value("ERF", oe.erf, "pam_designation"))


# ---------------------------------------------------------------------------
# Record creation
# ---------------------------------------------------------------------------
def create_employee(oe):
	error = employee_error(oe)
	if error:
		return None, error
	employee_name = get_employee_record_exists_for_job_offer_or_job_applicant(oe.job_offer, oe.job_applicant)
	values = {}
	if not employee_name:
		date_of_joining = frappe.db.get_value("Duty Commencement", oe.duty_commencement, "date_of_joining") if oe.duty_commencement else None
		employee = make_employee_from_job_offer(oe.job_offer)
		pam_designation = pam_designation_for(oe)
		if not pam_designation and employee.work_permit:
			return None, frappe._("Please set PAM Designation in Job Applicant or ERF!")
		employee.reports_to = oe.reports_to
		if not employee.one_fm_civil_id:
			employee.one_fm_civil_id = oe.civil_id
		if not employee.one_fm_nationality:
			employee.one_fm_nationality = oe.nationality
		employee.leave_policy = oe.leave_policy
		employee.salary_mode = oe.salary_mode
		employee.job_offer = oe.job_offer
		employee.job_applicant = oe.job_applicant
		employee.one_fm_first_name_in_arabic = oe.first_name_in_arabic
		employee.one_fm_second_name_in_arabic = oe.second_name_in_arabic
		employee.one_fm_third_name_in_arabic = oe.third_name_in_arabic
		employee.one_fm_fourth_name_in_arabic = oe.fourth_name_in_arabic
		employee.one_fm_last_name_in_arabic = oe.last_name_in_arabic
		employee.permanent_address = "Test"
		employee.one_fm_basic_salary = frappe.db.get_value("Job Offer", oe.job_offer, "base")
		employee.one_fm_pam_designation = pam_designation
		set_visa_and_pam_details(oe, employee)
		if date_of_joining:
			employee.date_of_joining = frappe.utils.getdate(date_of_joining)
			values["date_of_joining"] = employee.date_of_joining
		employee.company_email = oe.company_email
		if oe.company_email:
			employee.prefered_contact_email = "Company Email"
		employee.employment_type = oe.employment_type
		employee.attendance_by_timesheet = oe.attendance_by_timesheet
		employee.auto_attendance = oe.auto_attendance
		employee.one_fm_provide_accommodation_by_company = oe.provide_accommodation_by_company
		employee.insert()
		employee_name = employee.name

	values["employee"] = employee_name
	if frappe.db.get_value("Employee", employee_name, "user_id") and not oe.user_created:
		values["user_created"] = 1
	frappe.db.set_value("Onboard Employee", oe.name, values)

	if oe.employment_type != "Service Provider" and oe.duty_commencement:
		dc = frappe.get_doc("Duty Commencement", oe.duty_commencement)
		dc.employee = employee_name
		dc.save()
		if AUTO_CHECKIN_ON_JOINING_DAY:
			joining_day_attendance(dc)
	return employee_name, None


def joining_day_attendance(dc):
	# Was DutyCommencement.auto_checkin_candidate. Never stops the Employee creation: errors are logged.
	try:
		if frappe.utils.getdate(dc.date_of_joining) != frappe.utils.getdate():
			frappe.msgprint(frappe._("Make sure to roster employee before Duty Commencement start date."), alert=True, indicator="orange")
			return
		if frappe.db.exists("Shift Assignment", {"employee": dc.employee, "start_date": dc.date_of_joining}):
			frappe.msgprint(frappe._("Shift Assignment already created for this employee on Duty Commencement start date."), alert=True, indicator="orange")
			return
		insert_joining_day_shift_assignment({
			"start_date": dc.date_of_joining, "employee": dc.employee, "operations_role": dc.operations_role,
			"shift": dc.operations_shift, "site": dc.operations_site, "project": dc.project,
			"roster_type": JOINING_DAY_ROSTER_TYPE,
		})
		frappe.msgprint(frappe._("Shift Assignment created for today for this employee."), alert=True, indicator="green")
		shift_start = frappe.db.get_value("Operations Shift", dc.operations_shift, "start_time")
		if not shift_start:
			frappe.log_error(title="DUTY COMMENCEMENT", message="Could not auto checkin employee. No start time set for duty commencement shift")
			return
		now_time = frappe.utils.get_time(frappe.utils.now_datetime())
		if now_time >= frappe.utils.get_time(shift_start):
			site = frappe.db.get_value("Operations Shift", dc.operations_shift, "site")
			location = frappe.db.get_value("Operations Site", site, "site_location")
			latitude, longitude = frappe.db.get_value("Location", location, ["latitude", "longitude"])
			insert_joining_day_checkin({
				"employee": dc.employee, "log_type": "IN", "operations_shift": dc.operations_shift,
				"time": frappe.utils.now().split(".")[0],
				"device_id": frappe.utils.cstr(latitude) + "," + frappe.utils.cstr(longitude),
				"skip_auto_attendance": 0,
			})
			frappe.msgprint(frappe._("Auto checked-in employee as his shift has already started on date of joining."), alert=True, indicator="green")
		else:
			frappe.msgprint(frappe._("Please inform employee to check in at shift start time."), alert=True, indicator="orange")
	except Exception as e:
		frappe.log_error(message=str(e), title="DUTY COMMENCEMENT")


def create_employee_id(oe):
	if not oe.employee:
		return None, frappe._("Create the Employee first.")
	if oe.employee_id:
		return oe.employee_id, None
	card = frappe.new_doc("Employee ID")
	card.employee = oe.employee
	card.reason_for_request = "New ID"
	card.onboard_employee = oe.name
	card.insert()
	return card.name, None


def create_user(oe):
	if not oe.employee:
		return None, frappe._("Create the Employee first.")
	user_id = frappe.db.get_value("Employee", oe.employee, "user_id")
	if not user_id:
		if oe.user_created or not oe.company_email:
			return None, frappe._("Enter company email to create ERPNext User.!")
		user_id = insert_onboarding_user(oe.employee_name, oe.company_email, oe.role_profile, oe.employee)
		employee = frappe.get_doc("Employee", oe.employee)
		employee.user_id = user_id
		employee.create_user_permission = oe.create_user_permission
		employee.save()
	frappe.db.set_value("Onboard Employee", oe.name, "user_created", 1)
	return user_id, None


MAKERS = {"Create Employee": create_employee, "Create Employee ID": create_employee_id, "Create ERPNext User": create_user}

doc.reload()
act = task_data.get("action")
made, error = MAKERS[act](doc) if act in MAKERS else (None, frappe._("Unknown action {0}").format(act))
result["record_created"] = not error
result["created_record"] = made or ""
if error:
	frappe.msgprint(error, title=frappe._("Not created"), indicator="red")
elif made:
	frappe.msgprint(frappe._("{0}: {1}").format(act, made), indicator="green")
""",
	"Raise RFM from Onboarding": """# Raises the Request for Material for the tools the ERF lists (was the form's Create > Request for Material
# button, create_rfm_from_eo). Runs after the applicant attends orientation.
# Skipped when no tools are needed or an RFM is already linked. Safe to retry.
doc.reload()
rfm_name = None
if doc.tools_needed_for_work and doc.erf and not doc.request_for_material:
	tools = frappe.get_all(
		"ERF Tool Request Item",
		filters={"parent": doc.erf, "parenttype": "ERF"},
		fields=["item", "item_name", "quantity", "uom"],
		order_by="idx",
	)
	if tools:
		rfm = frappe.new_doc("Request for Material")
		rfm.requested_by = frappe.session.user
		rfm.type = "Onboarding"
		rfm.erf = doc.erf
		rfm.company = doc.company or frappe.defaults.get_global_default("company")
		rfm.target_warehouse = frappe.db.get_single_value("Stock Settings", "default_warehouse")
		rfm.schedule_date = doc.date_of_joining
		for tool in tools:
			rfm.append("items", {
				"requested_item_name": tool.item_name or tool.item,
				"requested_description": tool.item_name or tool.item,
				"qty": tool.quantity,
				"uom": tool.uom or "Nos",
				"schedule_date": doc.date_of_joining,
			})
		rfm.insert()
		frappe.db.set_value("Onboard Employee", doc.name, "request_for_material", rfm.name)
		rfm_name = rfm.name
		frappe.msgprint(frappe._("Request for Material {0} raised for the tools on the ERF.").format(rfm.name), indicator="green")
result["request_for_material"] = rfm_name or doc.request_for_material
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
		"context_doctype": "Onboard Employee",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	with patch("frappe.msgprint"):
		exec(SCRIPTS[script_name], namespace)
	return result


def library(script_name):
	"""The functions a script defines, without running its body."""
	namespace = {"frappe": frappe}
	code = SCRIPTS[script_name].split("\nMAKERS = ")[0]
	exec(code, namespace)
	return namespace


def onboarding(**kw):
	doc = frappe.new_doc("Onboard Employee")
	doc.name = "TEST-ONB"
	doc.update(kw)
	doc.reload = lambda: None
	return doc


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestCheckOnboardEmployeeAction(FrappeTestCase):
	def check(self, action, **kw):
		return run("Check Onboard Employee Action", onboarding(**kw), action=action)

	def test_inform_applicant_needs_location_or_date(self):
		self.assertFalse(self.check("Inform Applicant")["step_valid"])
		self.assertTrue(self.check("Inform Applicant", orientation_location="HQ")["step_valid"])

	def test_work_contract_needs_orientation_and_no_service_provider(self):
		self.assertFalse(self.check("Work Contract")["step_valid"])
		self.assertFalse(self.check("Work Contract", informed_applicant=1)["step_valid"])
		self.assertFalse(self.check("Work Contract", informed_applicant=1, applicant_attended=1, employment_type="Service Provider")["step_valid"])
		self.assertTrue(self.check("Work Contract", informed_applicant=1, applicant_attended=1)["step_valid"])

	def test_duty_commencement_needs_a_signed_work_contract(self):
		self.assertFalse(self.check("Duty Commencement", work_contract_status="Open")["step_valid"])
		self.assertTrue(self.check("Duty Commencement", work_contract_status="Applicant Signed")["step_valid"])

	def test_open_bank_account_needs_employee_and_bank_details(self):
		base = {"salary_mode": "Bank", "duty_commencement": "DC-TEST"}
		self.assertFalse(self.check("Open Bank Account", **base)["step_valid"])
		self.assertFalse(self.check("Open Bank Account", employee="EMP-TEST", **base)["step_valid"])
		self.assertTrue(self.check("Open Bank Account", employee="EMP-TEST", account_name="A", bank="B", iban="I", **base)["step_valid"])
		self.assertFalse(self.check("Open Bank Account", salary_mode="Cash")["step_valid"])

	def test_mark_completed_needs_enrolment(self):
		self.assertFalse(self.check("Mark Completed", employee="EMP-NOT-THERE")["step_valid"])
		self.assertTrue(self.check("Mark Completed", employment_type="Service Provider")["step_valid"])


class TestCreateOnboardingRecordRules(FrappeTestCase):
	def setUp(self):
		self.lib = library("Create Onboarding Record")

	def test_employee_refused_until_rules_pass(self):
		error = self.lib["employee_error"]
		self.assertTrue(error(onboarding(duty_commencement_status="Open")))
		ok = {"duty_commencement_status": "Applicant Signed and Uploaded", "job_offer": "JO-TEST"}
		self.assertTrue(error(onboarding(**ok)))
		self.assertTrue(error(onboarding(leave_policy="LP", **ok)))
		self.assertIsNone(error(onboarding(leave_policy="LP", reports_to="EMP-X", **ok)))
		self.assertIsNone(error(onboarding(leave_policy="LP", shift_working=1, **ok)))
		self.assertTrue(error(onboarding(leave_policy="LP", reports_to="EMP-X", employee="EMP-Y", **ok)))

	def test_service_provider_needs_no_duty_commencement(self):
		doc = onboarding(employment_type="Service Provider", leave_policy="LP", shift_working=1, job_offer="JO-TEST")
		self.assertIsNone(self.lib["employee_error"](doc))

	def test_employee_id_and_user_need_the_employee(self):
		self.assertTrue(self.lib["create_employee_id"](onboarding())[1])
		self.assertTrue(self.lib["create_user"](onboarding())[1])

	def test_unknown_action_creates_nothing(self):
		result = run("Create Onboarding Record", onboarding(), action="Something Else")
		self.assertFalse(result["record_created"])


class TestRaiseRFMFromOnboarding(FrappeTestCase):
	TOOLS = [
		frappe._dict(item="Laptop", item_name="Laptop", quantity=1, uom="Nos"),
		frappe._dict(item="Phone", item_name=None, quantity=2, uom=None),
	]

	def raise_rfm(self, tools=None, **kw):
		doc = onboarding(**kw)
		rfm = MagicMock()
		rfm.name = "RFM-TEST"
		real_get_all = frappe.get_all

		def get_all(doctype, *args, **kwargs):
			return (tools or []) if doctype == "ERF Tool Request Item" else real_get_all(doctype, *args, **kwargs)

		with patch("frappe.get_all", side_effect=get_all), patch("frappe.new_doc", return_value=rfm) as new_doc, \
				patch("frappe.db.set_value") as set_value:
			result = run("Raise RFM from Onboarding", doc)
		return result, rfm, new_doc, set_value

	def test_skipped_without_tools(self):
		for kw in ({}, {"tools_needed_for_work": 1}, {"erf": "ERF-TEST"}, {"tools_needed_for_work": 1, "erf": "ERF-TEST", "request_for_material": "RFM-OLD"}):
			result, _, new_doc, _ = self.raise_rfm(self.TOOLS, **kw)
			new_doc.assert_not_called()
		self.assertEqual(result["request_for_material"], "RFM-OLD")

	def test_skipped_when_the_erf_lists_no_tools(self):
		result, _, new_doc, _ = self.raise_rfm([], tools_needed_for_work=1, erf="ERF-TEST")
		new_doc.assert_not_called()
		self.assertIsNone(result["request_for_material"])

	def test_one_row_per_tool_and_linked_back(self):
		result, rfm, _, set_value = self.raise_rfm(self.TOOLS, tools_needed_for_work=1, erf="ERF-TEST", date_of_joining="2026-12-20")
		self.assertEqual(rfm.type, "Onboarding")
		self.assertEqual(rfm.erf, "ERF-TEST")
		rows = [c.args[1] for c in rfm.append.call_args_list]
		self.assertEqual([r["requested_item_name"] for r in rows], ["Laptop", "Phone"])
		self.assertEqual([r["qty"] for r in rows], [1, 2])
		self.assertEqual(rows[1]["uom"], "Nos")
		self.assertEqual(rows[0]["schedule_date"], "2026-12-20")
		rfm.insert.assert_called_once_with()
		set_value.assert_called_once_with("Onboard Employee", "TEST-ONB", "request_for_material", "RFM-TEST")
		self.assertEqual(result["request_for_material"], "RFM-TEST")


class TestInsertHelpers(FrappeTestCase):
	def test_officer_check(self):
		with patch("frappe.get_roles", return_value=["Onboarding Officer", "HR User"]), patch.dict(frappe.session, {"user": "officer@example.com"}):
			utils.check_onboarding_officer()
		with patch("frappe.get_roles", return_value=["HR User"]), patch.dict(frappe.session, {"user": "hr@example.com"}):
			self.assertRaises(frappe.PermissionError, utils.check_onboarding_officer)

	def test_helpers_refuse_a_user_without_the_role(self):
		with patch("frappe.get_roles", return_value=["Employee"]), patch.dict(frappe.session, {"user": "someone@example.com"}):
			self.assertRaises(frappe.PermissionError, utils.insert_onboarding_user, "A", "a@example.com", None, "a")
			self.assertRaises(frappe.PermissionError, utils.insert_joining_day_shift_assignment, {})
			self.assertRaises(frappe.PermissionError, utils.insert_joining_day_checkin, {})

	def test_user_is_inserted_for_an_officer_without_user_rights(self):
		email = "onboarding-helper-test@example.com"
		officer = "onboarding-officer-test@example.com"
		frappe.delete_doc_if_exists("User", email)
		# The new User links its creator, so the officer must exist.
		if not frappe.db.exists("User", officer):
			frappe.get_doc({"doctype": "User", "email": officer, "first_name": "Officer", "send_welcome_email": 0}).insert(ignore_permissions=True)
		with patch("frappe.get_roles", return_value=["Onboarding Officer"]), patch.dict(frappe.session, {"user": officer}):
			name = utils.insert_onboarding_user("Helper", email, None, None)
		self.assertEqual(name, email)
		self.assertTrue(frappe.db.exists("User", email))


class TestMovedLogicLeftTheController(FrappeTestCase):
	def test_lifecycle_methods_are_gone(self):
		from one_fm.hiring.doctype.onboard_employee.onboard_employee import OnboardEmployee

		for name in (
			"on_update", "validate_transition", "validate_on_complete", "inform_applicant",
			"mark_applicant_attended", "create_work_contract", "create_duty_commencement",
			"create_employee", "create_employee_id", "create_user_and_permissions", "create_bank_account",
			"create_loan", "create_rfm_from_eo", "create_mgrp", "create_103_form",
			"create_g2g_residency_payment_request",
		):
			self.assertFalse(hasattr(OnboardEmployee, name), name)
		self.assertFalse(hasattr(utils, "update_onboarding_doc_workflow_sate"))
