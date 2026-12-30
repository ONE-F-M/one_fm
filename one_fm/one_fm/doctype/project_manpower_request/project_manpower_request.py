# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder import DocType

# PMRs in these states no longer claim their linked employees
INACTIVE_PMR_STATES = ("Cancelled", "Rejected")


class ProjectManpowerRequest(Document):
	def validate(self):
		self.validate_unique_fulfilled_employees()

	def before_update_after_submit(self):
		self.validate_unique_fulfilled_employees()

	def validate_unique_fulfilled_employees(self):
		"""An employee can close only one PMR (HD-1958022).

		Only rows added in this save are checked against other PMRs, so the
		PMRs that were already double-linked before this check existed can
		still be edited. Deliberately ignores flags.ignore_mandatory: a
		duplicate is a data error whatever the mandatory flags say.
		"""
		employees = [d.employee for d in self.get("fulfilled_by_employees") if d.employee]

		repeated = sorted({e for e in employees if employees.count(e) > 1})
		if repeated:
			frappe.throw(
				_("Employee {0} is linked more than once in Closure Details.").format(
					", ".join(frappe.bold(e) for e in repeated)
				),
				title=_("Duplicate Employee"),
			)

		before = self.get_doc_before_save()
		already_linked = {d.employee for d in before.get("fulfilled_by_employees")} if before else set()
		new_employees = list(set(employees) - already_linked)
		if not new_employees:
			return

		# Query Builder rather than get_list: the check must see every PMR,
		# including ones the current user has no read permission on.
		Pmr = DocType("Project Manpower Request")
		Linked = DocType("PMR Fulfilled Employee")
		clashes = (
			frappe.qb.from_(Linked)
			.join(Pmr).on(Linked.parent == Pmr.name)
			.select(Linked.employee, Linked.employee_name, Pmr.name, Pmr.workflow_state, Pmr.project_allocation)
			.where(Linked.parenttype == "Project Manpower Request")
			.where(Linked.parentfield == "fulfilled_by_employees")
			.where(Linked.employee.isin(new_employees))
			.where(Pmr.name != self.name)
			.where(Pmr.docstatus < 2)
			.where(Pmr.workflow_state.isnull() | Pmr.workflow_state.notin(INACTIVE_PMR_STATES))
			.orderby(Linked.employee)
		).run(as_dict=True)

		if clashes:
			lines = "".join(
				"<li>{0} ({1}): {2} ({3}, {4})</li>".format(
					frappe.bold(c.employee), c.employee_name or "",
					frappe.bold(c.name), c.project_allocation or "", c.workflow_state or "",
				)
				for c in clashes
			)
			frappe.throw(
				_("These employees already close another Project Manpower Request and cannot be linked here:")
				+ f"<ul>{lines}</ul>",
				title=_("Employee Already Linked"),
			)
