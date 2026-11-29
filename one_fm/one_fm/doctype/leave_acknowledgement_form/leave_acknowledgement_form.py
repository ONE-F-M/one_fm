# Copyright (c) 2025, ONE FM and contributors
# For license information, please see license.txt

from datetime import datetime

import frappe
from frappe.model.document import Document
from frappe.query_builder import DocType
from frappe.query_builder.functions import Sum
from frappe.utils import now_datetime






class LeaveAcknowledgementForm(Document):
	# The lifecycle runs on the Processa map "Leave Acknowledgement Lifecycle";
	# the "Activate Acknowledgement" script task sets is_active.
	pass




def get_employees_with_cf_leaves_over_threshold():
	try:
		date = now_datetime().date()
		threshold = frappe.db.get_single_value("HR Settings", "annual_leave_threshold") or 60
		leave_type = "Annual Leave"

		excluded_employees = frappe.db.sql("""
				SELECT employee
				FROM `tabLeave Acknowledgement Form`
				WHERE 
					workflow_state IN ('Pending Confirmation', 'Pending HR')
					AND YEAR(creation) = YEAR(CURDATE())
			""", as_dict=True)


		Ledger = DocType("Leave Ledger Entry")
		LeaveAllocation = DocType("Leave Allocation")

		query = (
			frappe.qb.from_(Ledger)
			.inner_join(LeaveAllocation).on(Ledger.transaction_name == LeaveAllocation.name)
			.select(Ledger.employee, Sum(Ledger.leaves).as_("cf_leaves"))
			.where(
				(Ledger.from_date <= date)
				& (Ledger.docstatus == 1)
				& (Ledger.transaction_type == "Leave Allocation")
				& (Ledger.is_expired == 0)
				& (Ledger.is_lwp == 0)
				& (Ledger.is_carry_forward == 1)
				& (Ledger.to_date.between(LeaveAllocation.from_date, LeaveAllocation.to_date))
				& (LeaveAllocation.from_date <= date)
				& (date <= LeaveAllocation.to_date)
			)
		)

		if leave_type:
			query = query.where(Ledger.leave_type == leave_type)

		if excluded_employees:
			query = query.where(Ledger.employee.notin([obj.get("employee", "") for obj in excluded_employees]))

		query = query.groupby(Ledger.employee)
		query = query.having(Sum(Ledger.leaves) >= threshold)

		results = query.run(as_dict=True)

		employee_details = frappe.get_all(
			"Employee",
			filters={"name": ["in", [row.employee for row in results]]},
			fields=["name", "custom_civil_id_assurance_level"]
		)

		return {
			emp["name"]: emp.get("custom_civil_id_assurance_level", "")
			for emp in employee_details
		}

	except Exception:
		frappe.log_error(message=frappe.get_traceback(), title="Error fetching employees with leaves more than the threshold")
		return {}
		



def generate_leave_acknowledgement():
	employees = get_employees_with_cf_leaves_over_threshold()

	if employees:
		for emp in employees.keys():
			doc = frappe.get_doc({
				"doctype": "Leave Acknowledgement Form",
				"employee": emp
			})
			doc.insert(ignore_permissions=True)

			new_state = "Pending Confirmation" if employees.get(emp) == "High" else "Pending HR"
			frappe.db.set_value("Leave Acknowledgement Form", doc.name, "workflow_state", new_state)

		frappe.db.commit()

