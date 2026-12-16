# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, getdate, today

# Server Script holding the rules the process owner may change (notice period, routing, required fields).
RESIGNATION_RULES = "Resignation — Rules"
# Friday and Saturday (date.weekday() values); the working week is Sunday to Thursday.
WEEKEND_DAYS = (4, 5)

# States at which the employee/actor is still reviewing -- i.e. the states a
# resignation departs FROM via a reviewer's own transition. Used to figure out
# which step's remarks (Negotiation / Performance / Complaints) must exist
# before the document is allowed to leave that state.
REVIEW_STATES = (
	"Pending Line Manager",
	"Pending Supervisor",
	"Pending T4 Admin",
	"Pending Janitorial Head Supervisor",
	"Pending Security Manager",
	"Pending Project Manager",
)

# Friendly label for a departed stage, used only when writing a Remarks
# History log entry.
STAGE_LABELS = {
	"Pending Line Manager": "Line Manager",
	"Pending Supervisor": "Supervisor",
	"Pending T4 Admin": "T4 Admin",
	"Pending Janitorial Head Supervisor": "Janitorial Head Supervisor",
	"Pending Security Manager": "Security Manager",
	"Pending Project Manager": "Project Manager",
}


def resignation_rules():
	"""The functions and constants of the site's "Resignation — Rules" Server Script."""
	from one_fm.one_fm.processa_rules import site_rules

	rules = site_rules(RESIGNATION_RULES)
	if rules is None:
		frappe.throw(
			_("Server Script {0} is missing. Import the Employee Resignation process configuration.").format(
				RESIGNATION_RULES
			)
		)
	return rules


class EmployeeResignation(Document):
	def validate(self):
		rules = resignation_rules()
		self.set_fixed_dates(rules)
		self.set_allocations(rules)
		self.set_current_salary()
		self.classify_t4_route(rules)
		self.set_supervisor()
		self.set_t4_admin()
		self.set_cleaning_head_supervisor()
		self.set_security_manager()
		self.set_project_manager()
		self.validate_employee_permissions()
		self.set_employee_allocation_details()
		self.validate_resignation_letter()
		self.validate_step_remarks(rules)

		# Enforce relieving_date explicitly before forwarding out of any review stage
		if self.get("workflow_state") in REVIEW_STATES + ("Approved",):
			if not self.relieving_date or not self.resignation_initiation_date:
				frappe.throw(
					_("Resignation Initiation Date and Relieving Date are mandatory at this stage."),
					title=_("Missing Required Fields")
				)

		# Enforce Project Manager and Offboarding Officer during the final stages.
		# Project Manager only applies to the Shift path -- Non-Shift's Line
		# Manager approves directly into "Approved" without ever routing through
		# Project Manager at all. Offboarding Officer applies to both branches.
		state = self.get("workflow_state")
		if state in ("Pending Project Manager", "Approved"):
			if not self.project_manager and self.shift_working:
				frappe.throw(_("Please specify the <b>Project Manager</b> before saving or submitting."))
			if not self.offboarding_officer:
				frappe.throw(_("Please specify the <b>Offboarding Officer</b> before saving or submitting."))

		# Enforce replacement_required explicitly for Project Manager / Approved.
		# Non-shift-workers never reach the Project Manager stage at all (Line
		# Manager is the sole final approver for that branch), so they're
		# auto-exempted rather than forced to answer.
		if self.get("workflow_state") == "Approved":
			if not self.shift_working:
				self.replacement_required = "No"
			elif not self.replacement_required:
				frappe.throw(
					_("You must explicitly select Yes or No for 'Is a Replacement Required?' before you can approve and spawn a PMR."),
					title=_("Replacement Required")
				)

		# The replacement details feed the PMR the map creates after approval.
		if self.replacement_required == "Yes" and self.get("workflow_state") in ("Pending Project Manager", "Approved"):
			missing = [_(label) for field, label in rules["REPLACEMENT_DETAIL_FIELDS"] if not self.get(field)]
			if missing:
				frappe.throw(
					_("Please specify {0} before approving, since a replacement is required.").format(", ".join(missing)),
					title=_("Missing Replacement Details")
				)

		self.validate_dates()
		self.status = (
			"Approved" if self.workflow_state == "Approved"
			else ("Withdrawn" if self.workflow_state == "Withdrawn" else "Pending")
		)

	def set_fixed_dates(self, rules=None):
		"""Initiation is the day the resignation is submitted and Relieving Date follows from it; neither is entered by hand."""
		before = self.get_doc_before_save()
		draft_states = (None, "", "Draft")
		if (
			self.is_new()
			or self.get("workflow_state") in draft_states
			or (before and before.get("workflow_state") in draft_states)
		):
			self.resignation_initiation_date = today()
			self.relieving_date = (rules or resignation_rules())["relieving_date"](self.resignation_initiation_date)
			return

		# Approved Date Adjustments write relieving_date with db_set, so they do not pass through here.
		if before and (
			self.has_value_changed("resignation_initiation_date") or self.has_value_changed("relieving_date")
		):
			frappe.throw(
				_("Resignation Initiation Date and Relieving Date are set automatically and cannot be changed. Use a Resignation Date Adjustment to change the Relieving Date."),
				title=_("Dates Are Fixed"),
			)

	def get_processa_editable_fields(self):
		"""Fields the mobile app may change at the current step of the Processa map."""
		if self.workflow_state in ("Draft", "Pending Relieving Date Correction"):
			return ["resignation_letter"]
		return []

	def validate_step_remarks(self, rules=None):
		"""Every review stage must record its Negotiation / Performance / Complaints
		remarks before the document can move past that stage -- remarks are
		entered before the transition fires, never after. Performance,
		Complaints, and Resignation Negotiation Remarks are shared, reused
		fields (not a per-stage history), so on a successful transition the
		filled-in remarks are appended to the read-only Remarks History log
		and the live fields are cleared -- otherwise the next stage's actor
		could advance without ever writing their own remarks, since the
		previous stage's text would still be sitting there satisfying the
		check. The log itself keeps the full chain, in order."""
		state = self.get("workflow_state")
		if not state or state in ("Draft", "Pending Relieving Date Correction", "Withdrawn"):
			return

		before = self.get_doc_before_save()
		departing_state = before.get("workflow_state") if before else None

		if departing_state and departing_state != state and departing_state in REVIEW_STATES:
			if not all(self.get(f) for f in (rules or resignation_rules())["STEP_REMARK_FIELDS"]):
				frappe.throw(
					_("Please record Negotiation, Performance, and Complaints remarks for the <b>{0}</b> stage before proceeding.").format(departing_state),
					title=_("Missing Remarks")
				)

			entry = "\n".join([
				f"{STAGE_LABELS.get(departing_state, departing_state)}:",
				f"Performance: {self.performance_remarks}",
				f"Complaints: {self.complaints_remarks}",
				f"Negotiation: {self.negotiation_remarks}",
			])
			self.remarks_log = f"{self.remarks_log}\n\n{entry}" if self.remarks_log else entry

			self.negotiation_remarks = None
			self.performance_remarks = None
			self.complaints_remarks = None

	def validate_dates(self):
		if self.resignation_initiation_date and self.relieving_date:
			if self.relieving_date < self.resignation_initiation_date:
				frappe.throw(_("Relieving Date cannot be before Resignation Initiation Date."))

	def validate_employee_permissions(self):
		# Standard employees can only resign themselves, unless they are acting in an authorized workflow capacity
		roles = frappe.get_roles()
		authorized_roles = ["HR Manager", "System Manager"]
		
		if any(role in roles for role in authorized_roles):
			return
			
		# Allow workflow assignees to modify the document
		if frappe.session.user in [
			self.supervisor, self.t4_admin, self.cleaning_head_supervisor,
			self.security_manager, self.project_manager, self.offboarding_officer,
		]:
			return

		# Allow Operation Admin, T4 Admin, and Transportation Manager to edit replacement details in Pending Project Manager state.
		# Restricted to just those fields server-side too -- the JS only locks the form
		# UI, which doesn't stop a direct save/API call from touching anything else.
		if self.get("workflow_state") == "Pending Project Manager" and any(role in roles for role in ["Operation Admin", "T4 Admin", "Transportation Manager"]):
			allowed_fields = {"replacement_required", "replacement_priority", "replacement_nationality", "replacement_gender", "replacement_salary"}
			before = self.get_doc_before_save()
			if before:
				for df in self.meta.fields:
					if df.fieldname in allowed_fields:
						continue
					if df.fieldtype in ("Table", "Table MultiSelect"):
						before_employees = [d.employee for d in (before.get(df.fieldname) or [])]
						after_employees = [d.employee for d in (self.get(df.fieldname) or [])]
						if before_employees != after_employees:
							frappe.throw(_("You can only edit the replacement decision fields at this stage."), frappe.PermissionError)
						continue
					if self.get(df.fieldname) != before.get(df.fieldname):
						frappe.throw(_("You can only edit the replacement decision fields at this stage."), frappe.PermissionError)
			return

		linked_employee = frappe.db.get_value("Employee", {"user_id": frappe.session.user})
		if not linked_employee:
			frappe.throw(_("Your user account is not linked to an Employee profile. You cannot initiate resignations."))

		if self.employee and self.employee != linked_employee:
			frappe.throw(_("You can only submit a resignation for yourself."), frappe.PermissionError)

	def set_employee_allocation_details(self):
		# Set project/designation from the resigning employee's profile (needed to spawn PMR later)
		if not self.employee:
			return

		emp_data = frappe.db.get_value("Employee", self.employee, ["project", "designation", "employee_name"], as_dict=True)
		if not emp_data:
			return

		if not emp_data.project:
			frappe.throw(_("Employee <b>{0} ({1})</b> has no <b>Project</b> assigned in their profile. Please update the Employee profile first.").format(emp_data.employee_name, self.employee))

		if not emp_data.designation:
			frappe.throw(_("Employee <b>{0} ({1})</b> has no <b>Designation</b> assigned in their profile. Please update the Employee profile first.").format(emp_data.employee_name, self.employee))

		self.project_allocation = emp_data.project
		self.designation = emp_data.designation

	def validate_resignation_letter(self):
		# We only strictly enforce the attachment if the document is being submitted
		# or if it's moving beyond the Draft phase to a supervisor.
		if self.docstatus == 0 and self.get("workflow_state") in (None, "Draft", ""):
			return

		if not self.employee:
			return

		if not self.resignation_letter:
			emp_name = frappe.db.get_value("Employee", self.employee, "employee_name") or self.employee
			frappe.throw(_("Missing Resignation Letter for <b>{0}</b>. Please attach the file before submitting.").format(str(emp_name)), title=_("Missing Attachments"))

	def on_update(self):
		self.sync_status_to_employee()

	def set_allocations(self, rules=None):
		if not self.employee:
			return
		emp = frappe.db.get_value("Employee", self.employee, ["site", "project", "department", "shift", "custom_operations_role_allocation", "shift_working"], as_dict=True)
		if emp:
			self.site_allocation = emp.site
			self.project_allocation = emp.project
			self.department = emp.department
			self.shift_allocation = emp.shift
			self.operations_role_allocation = emp.custom_operations_role_allocation
			self.shift_working = emp.shift_working or 0

		self.shift_category = (rules or resignation_rules())["shift_category"](self.project_allocation, self.shift_working)

	def classify_t4_route(self, rules=None):
		"""Which T4 sub-team this resignation routes to, from the employee's Designation."""
		self.t4_route = (rules or resignation_rules())["t4_route"](self.shift_category, self.designation)

	def set_current_salary(self):
		if not self.employee:
			return
		self.current_salary = frappe.db.get_value("Employee", self.employee, "one_fm_basic_salary")

	def set_supervisor(self):
		# Only auto-resolve supervisor if it hasn't already been set manually
		if self.get("supervisor"):
			return

		if not self.employee:
			return

		from one_fm.utils import get_approver
		# Single-employee shape (#6519) with WI-001814's site-supervisor routing:
		# version-15's sole change to this file was the skip_shift_supervisor flag.
		approver_emp = get_approver(self.employee, skip_shift_supervisor=True)
		if approver_emp:
			user_id = frappe.db.get_value("Employee", approver_emp, "user_id")
			if user_id and frappe.db.exists("User", user_id):
				self.supervisor = user_id
				return

		self.supervisor = None

	def set_t4_admin(self):
		if self.shift_category != "T4" or self.get("t4_admin"):
			return
		self.t4_admin = self._first_user_with_role("T4 Admin")

	def set_cleaning_head_supervisor(self):
		if self.t4_route != "Janitorial" or self.get("cleaning_head_supervisor"):
			return
		self.cleaning_head_supervisor = self._first_user_with_role("Janitorial Head Supervisor")

	def set_security_manager(self):
		if self.t4_route != "Security" or self.get("security_manager"):
			return
		self.security_manager = self._first_user_with_role("Security Manager")

	def set_project_manager(self):
		# Applies to both T4 and Operations branches once they reach Project Manager.
		if self.get("project_manager"):
			return
		if not self.project_allocation:
			return

		# Project's own "Project Manager" field links to Employee, not User --
		# resolve it to the user account before assigning.
		pm_employee = frappe.db.get_value("Project", self.project_allocation, "project_manager")
		if pm_employee:
			user_id = frappe.db.get_value("Employee", pm_employee, "user_id")
			if user_id and frappe.db.exists("User", user_id):
				self.project_manager = user_id
				return

		self.project_manager = self._first_user_with_role("Project Manager")

	@staticmethod
	def _first_user_with_role(role):
		from frappe.utils.user import get_users_with_role
		users = get_users_with_role(role)
		return users[0] if users else None

	def on_submit(self):
		self.sync_status_to_employee()
		if self.employee:
			if self.resignation_letter:
				file_name = self.resignation_letter.split('/')[-1] if '/' in self.resignation_letter else self.resignation_letter

				if not frappe.db.exists("File", {"attached_to_doctype": "Employee", "attached_to_name": self.employee, "file_url": self.resignation_letter}):
					try:
						from frappe.utils.file_manager import save_url
						save_url(self.resignation_letter, file_name, "Employee", self.employee, "Home/Attachments", is_private=1)
					except Exception as e:
						frappe.log_error("Error attaching resignation file to Employee", str(e))

			frappe.db.set_value("Employee", self.employee, {
				"resignation_date": self.resignation_initiation_date,
				"resignation_letter_date": self.resignation_initiation_date,
				"relieving_date": self.relieving_date,
				"reason_for_leaving": self.reason_for_exit,
				"current_resignation": self.name
			})


	def on_trash(self):
		if self.employee:
			frappe.db.set_value("Employee", self.employee, {
				"resignation_status": "",
				"current_resignation": ""
			})

	def sync_status_to_employee(self):
		if not self.employee:
			return
		status = self.workflow_state or "Draft"
		update_data = {
			"resignation_status": status,
			"current_resignation": self.name,
			"resignation_date": self.resignation_initiation_date,
			"resignation_letter_date": self.resignation_initiation_date,
			"relieving_date": self.relieving_date,
			"reason_for_leaving": self.reason_for_exit,
		}
		frappe.db.set_value("Employee", self.employee, update_data, update_modified=False)


def get_hr_visit_date(relieving_date):
	"""The first working day after the Relieving Date, when the employee should visit HR."""
	visit_date = add_days(getdate(relieving_date), 1)
	while visit_date.weekday() in WEEKEND_DAYS:
		visit_date = add_days(visit_date, 1)
	return visit_date


@frappe.whitelist()
def get_employee_resignation_details(employee: str = None):
	"""Secure backend fetch to bypass frontend permission limits for restricted roles."""
	if not employee:
		return {}

	emp_data = frappe.db.get_value("Employee", employee, 
		["project", "department", "designation", "site", "employment_type", "shift", "custom_operations_role_allocation", "employee_name", "reports_to", "shift_working"], 
		as_dict=True)

	if not emp_data:
		return {}

	result = emp_data.copy()

	# Fetch Supervisor User ID
	if result.get("reports_to"):
		result["supervisor_id"] = frappe.db.get_value("Employee", result.get("reports_to"), "user_id")

	# Fetch Site Details
	if result.get("site"):
		site_data = frappe.db.get_value("Operations Site", result.get("site"),
			["site_supervisor"], as_dict=True)
		if site_data and site_data.get("site_supervisor"):
			result["site_supervisor_id"] = frappe.db.get_value("Employee", site_data.get("site_supervisor"), "user_id")

	return result


@frappe.whitelist()
def get_autocomplete_options() -> dict:
	"""Fetch all genders and nationalities for the replacement_gender/replacement_nationality Autocomplete fields."""
	if not frappe.has_permission("Employee Resignation", "read"):
		frappe.throw(_("Not permitted to access resignation details."), frappe.PermissionError)

	genders = frappe.get_all("Gender", fields=["name"], order_by="name asc")
	nationalities = frappe.get_all("Nationality", fields=["name"], order_by="name asc")

	return {
		"nationalities": [n.name for n in nationalities if n.name],
		"genders": [g.name for g in genders if g.name]
	}



STEP_APPROVER_FIELDS = {
	"Pending Line Manager": "supervisor",
	"Pending Supervisor": "supervisor",
	"Pending Project Manager": "project_manager",
}
RESIGNATION_CHANGE_DOCTYPES = ("Employee Resignation Withdrawal", "Employee Resignation Date Adjustment")


def hand_over_in_process_approvals():
	"""Daily: move a pending withdrawal or date adjustment step to the employee's current approver."""
	for doctype in RESIGNATION_CHANGE_DOCTYPES:
		names = frappe.get_all(doctype, filters={"workflow_state": ["in", list(STEP_APPROVER_FIELDS)]}, pluck="name")
		for name in names:
			frappe.db.savepoint("hand_over_approval")
			try:
				hand_over_approval(frappe.get_doc(doctype, name))
			except Exception:
				# One record the new approver cannot be assigned must not undo the others
				frappe.db.rollback(save_point="hand_over_approval")
				frappe.log_error(
					title=_("Approval hand-over failed for {0}").format(name),
					reference_doctype=doctype,
					reference_name=name,
				)


def hand_over_approval(doc):
	from frappe.desk.form.assign_to import add, remove

	field = STEP_APPROVER_FIELDS[doc.workflow_state]
	old_approver = doc.get(field)
	doc.set_approver()
	new_approver = doc.get(field)
	if not new_approver or new_approver == old_approver:
		return

	doc.db_set(field, new_approver)
	old_assignment = {
		"reference_type": doc.doctype,
		"reference_name": doc.name,
		"allocated_to": old_approver,
		"status": "Open",
	}
	if old_approver and frappe.db.exists("ToDo", old_assignment):
		remove(doc.doctype, doc.name, old_approver)
	add({
		"assign_to": [new_approver],
		"doctype": doc.doctype,
		"name": doc.name,
		"description": _("{0} {1} is waiting for your approval").format(_(doc.doctype), doc.name),
	})
