# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, nowdate

CHECKER_PROCESS = "Initiate Roster Client Day Off Checker Scheduler"





class RosterClientDayOffChecker(Document):
	def autoname(self):
		# Standard name format
		self.name = f"OPR-RCDOC-{self.employee}-{self.monthweek}"
		
		# Check if name already exists
		if frappe.db.exists("Roster Client Day Off Checker", self.name):
			# Append suffix -1, -2, etc. until unique
			count = 1
			while True:
				new_name = f"{self.name}-{count}"
				if not frappe.db.exists("Roster Client Day Off Checker", new_name):
					self.name = new_name
					break
				count += 1


@frappe.whitelist(methods=["POST"])
def generate_client_day_off_checker():
	"""Start the Processa map that creates today's Client Day Off checkers."""
	allowed_roles = ["Operation Admin", "Operations Manager", "Projects Manager", "System Manager"]
	if not any(frappe.db.exists("Has Role", {"parent": frappe.session.user, "role": role}) for role in allowed_roles):
		frappe.throw(
			msg=_("You do not have permission to run the Client Day Off Checker. Required role: Operation Admin, Operations Manager, or Projects Manager."),
			title=_("Not Permitted"),
			exc=frappe.PermissionError,
		)
	model = frappe.db.get_value("BPMN Process Model", {"process_name": CHECKER_PROCESS, "is_active": 1})
	if not model:
		frappe.throw(_("The Initiate Roster Client Day Off Checker Scheduler process is not active."))
	frappe.enqueue(start_checker_process, queue="long", timeout=4000, model_name=model)


def start_checker_process(model_name: str):
	from processa.api.instances import start_process

	# The roles allowed to start the run cannot create checkers.
	frappe.set_user("Administrator")  # nosemgrep: frappe-semgrep-rules.rules.security.frappe-setuser
	start_process(model_name)



@frappe.whitelist()
def get_take_action_data(checker: str) -> dict:
	"""
	Redirect path and roster filters for the Take Action button (WI-001690).

	Returns the same {path, params} shape as the Contract Compliance Checker's
	equivalent, so the client handling is identical.

	The checker stores the employee's allocations as plain text (project_allocation,
	site_allocation, shift_allocation) and carries no operations role, so anything
	missing is resolved from the Employee record - which is also where the role lives.
	"""
	doc = frappe.get_doc("Roster Client Day Off Checker", checker)
	doc.check_permission("read")

	employee = (
		frappe.db.get_value(
			"Employee",
			doc.employee,
			["project", "site", "shift", "custom_operations_role_allocation", "employee_id", "employee_name"],
			as_dict=True,
		)
		or frappe._dict()
	)

	# The roster reads these off the query string in setup_staff_filters(); year and
	# month drive which month the calendar opens on.
	date = getdate(doc.date) if doc.date else getdate(nowdate())

	return {
		"path": "/app/roster",
		"params": {
			"main_view": "roster",
			"sub_view": "roster",
			"employee_id": doc.employee_id or employee.employee_id,
			"employee_name": doc.employee_name or employee.employee_name,
			"project": doc.project_allocation or employee.project,
			"site": doc.site_allocation or employee.site,
			"shift": doc.shift_allocation or employee.shift,
			"operations_role": employee.custom_operations_role_allocation,
			"year": str(date.year),
			"month": str(date.month),
		},
	}
