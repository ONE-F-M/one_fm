# -*- coding: utf-8 -*-
# Copyright (c) 2021, ONE FM and contributors
# For license information, please see license.txt
"""An employee's penalty ledger: one Penalty Deduction Details row per penalty with deduction days.

The Penalty process adds the row when a penalty is created ("Append Penalty Deduction Details")
and recalculates the totals ("Recalculate Ledger Totals"). sync_penalty_ledger_row brings a row in
line after a penalty's deduction days change, with the same amounts and the same totals rules.
"""

import frappe
from frappe.model.document import Document
from frappe.utils import cint, flt, now_datetime


class PenaltyDeductionSchedules(Document):
	pass


def get_single_day_amount(employee):
	"""Basic salary / 26 from the employee's latest submitted Salary Structure Assignment, or 0."""
	basic_component = frappe.db.get_single_value("HR and Payroll Additional Settings", "basic_salary_component")
	assignment = frappe.get_all(
		"Salary Structure Assignment",
		filters={"employee": employee, "docstatus": 1},
		fields=["salary_structure", "base"],
		order_by="from_date desc",
		limit=1,
	)
	if not (basic_component and assignment):
		return 0

	detail = frappe.get_all(
		"Salary Detail",
		filters={
			"parenttype": "Salary Structure",
			"parent": assignment[0].salary_structure,
			"salary_component": basic_component,
		},
		fields=["amount_based_on_formula", "formula", "amount"],
		limit=1,
	)
	if not detail:
		return 0

	if detail[0].amount_based_on_formula:
		basic = flt(frappe.safe_eval(detail[0].formula, None, {"base": flt(assignment[0].base)}))
	else:
		basic = flt(detail[0].amount)
	return basic / 26


def sync_penalty_ledger_row(penalty_name):
	"""Set the penalty's ledger row to its current deduction days and damages, adding the row when
	the penalty now has something to deduct, then recalculate the ledger totals."""
	penalty = frappe.db.get_value(
		"Penalty",
		penalty_name,
		["recipient_employee", "recipient_name", "damage_amount", "penalty_issuance_time"],
		as_dict=True,
	)
	if not (penalty and penalty.recipient_employee):
		return

	days = sum(
		flt(deduction)
		for deduction in frappe.get_all(
			"Penalty Issuance Details",
			filters={"parenttype": "Penalty", "parent": penalty_name},
			pluck="deduction",
		)
	)
	damages = flt(penalty.damage_amount)

	schedule = frappe.db.get_value("Penalty Deduction Schedules", {"employee": penalty.recipient_employee})
	row = None
	if schedule:
		row = frappe.db.get_value(
			"Penalty Deduction Details",
			{"parenttype": "Penalty Deduction Schedules", "parent": schedule, "penalty": penalty_name},
		)
	if not row and not (days or damages):
		return

	values = {
		"deduction_days": cint(days),
		"total_deduction_amount": flt(days * get_single_day_amount(penalty.recipient_employee) + damages, 3),
	}

	if row:
		frappe.db.set_value("Penalty Deduction Details", row, values, update_modified=False)
	else:
		now = now_datetime()
		user = frappe.session.user
		stamps = {"owner": user, "modified_by": user, "creation": now, "modified": now}
		if not schedule:
			schedule = frappe.generate_hash(length=10)
			frappe.get_doc(
				dict(
					doctype="Penalty Deduction Schedules",
					name=schedule,
					employee=penalty.recipient_employee,
					employee_name=penalty.recipient_name,
					total_deduction_days=0,
					settled_deduction_days=0,
					remaining_days=0,
					**stamps,
				)
			).db_insert()

		row_count = frappe.db.count(
			"Penalty Deduction Details",
			{"parenttype": "Penalty Deduction Schedules", "parent": schedule},
		)
		frappe.get_doc(
			dict(
				doctype="Penalty Deduction Details",
				name=frappe.generate_hash(length=10),
				parent=schedule,
				parenttype="Penalty Deduction Schedules",
				parentfield="deduction_details",
				idx=row_count + 1,
				penalty=penalty_name,
				issuance_time=penalty.penalty_issuance_time,
				**values,
				**stamps,
			)
		).db_insert()

	recalculate_ledger_totals(schedule)


def recalculate_ledger_totals(schedule):
	"""Total, settled and remaining deduction days, as the "Recalculate Ledger Totals" script sets them."""
	employee = frappe.db.get_value("Penalty Deduction Schedules", schedule, "employee")

	total_deduction_days = sum(
		cint(days)
		for days in frappe.get_all(
			"Penalty Deduction Details",
			filters={"parenttype": "Penalty Deduction Schedules", "parent": schedule},
			pluck="deduction_days",
		)
	)

	deductions = frappe.get_all(
		"Penalty Deduction",
		filters={"employee": employee, "docstatus": 1, "single_day_amount": [">", 0]},
		fields=["deducted_amount", "single_day_amount"],
	)
	# Floor division keeps only whole settled days
	settled_deduction_days = sum(
		int(flt(d.deducted_amount) // flt(d.single_day_amount)) for d in deductions
	)

	frappe.db.set_value(
		"Penalty Deduction Schedules",
		schedule,
		{
			"total_deduction_days": total_deduction_days,
			"settled_deduction_days": settled_deduction_days,
			"remaining_days": max(total_deduction_days - settled_deduction_days, 0),
		},
		update_modified=False,
	)
