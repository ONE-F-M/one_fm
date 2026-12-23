# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt
"""A penalty issued to an employee.

The Penalty Lifecycle process sets it Issued and notifies the recipient; the monthly Penalty
Deduction process deducts it.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder import DocType
from frappe.utils import add_to_date, cstr, flt, get_datetime, getdate, now_datetime, nowdate

# The penalty matrix has six occurrence columns; the sixth (Termination) applies from then on.
MAX_OCCURRENCE = 6

# Deduction days have been set at issuance since this date. Earlier penalties count toward the
# occurrence number but are never renumbered (HR decision on HD 1993616).
DEDUCTION_AT_ISSUANCE_FROM = "2026-10-01"


class Penalty(Document):
	def before_insert(self):
		if not self.recipient_user and self.recipient_employee:
			self.recipient_user = frappe.db.get_value("Employee", self.recipient_employee, "user_id")
		self.set_occurrences()

	def validate(self):
		self.validate_self_issuance()

	def on_update(self):
		# Only while the penalty is inserted, and only once it is in the database: a penalty that
		# fails its checks or its insert never renumbers the others.
		if self.flags.in_insert and self.recipient_employee:
			self.renumber_later_occurrences()

	def validate_self_issuance(self):
		if self.recipient_employee == self.issuer_employee:
			frappe.throw(_("Penalty recepient and issuer cannot be the same Employee."))

	def set_occurrences(self):
		"""Number each penalty type by its place among the employee's penalties of that type in
		date order, and take the levy and deduction days for that occurrence from the active
		penalty matrix, so the deduction is known at issuance."""
		for penalty_type, rows in self.get_rows_by_type().items():
			for entry in number_occurrences(self.recipient_employee, penalty_type, self.get_new_entries(rows)):
				if entry.new_row:
					levied, days = get_penalty_levied(min(entry.occurrence, MAX_OCCURRENCE), penalty_type)
					entry.new_row.occurence_number = entry.occurrence
					entry.new_row.period_start_date = entry.period_start_date
					entry.new_row.period_lapse_date = entry.period_lapse_date
					entry.new_row.penalty_levied = levied
					entry.new_row.deduction = flt(days)

	def renumber_later_occurrences(self):
		"""A back dated penalty moves the employee's later penalties of the same type up by one.
		Renumber those that are not deducted yet and bring their ledger rows in line.

		This penalty is saved even if that fails: the HR Enquiry process inserts penalties from a
		process step, and a renumbering problem must not stop the penalty itself."""
		frappe.db.savepoint("renumber_penalty_occurrences")
		try:
			changed = set()
			for penalty_type in self.get_rows_by_type():
				changed |= renumber_occurrences(self.recipient_employee, penalty_type, skip=self.name)
			sync_ledger(changed)
		except frappe.QueryDeadlockError:
			# The database has already rolled the whole transaction back, savepoint included.
			raise
		except Exception:
			frappe.db.rollback(save_point="renumber_penalty_occurrences")
			frappe.log_error(
				title=f"Penalty occurrence renumbering failed for {self.recipient_employee}",
				message=frappe.get_traceback(),
				reference_doctype="Employee",
				reference_name=self.recipient_employee,
			)
		else:
			frappe.db.release_savepoint("renumber_penalty_occurrences")

	def get_rows_by_type(self):
		rows_by_type = {}
		for row in self.penalty_details:
			if row.penalty_type:
				rows_by_type.setdefault(row.penalty_type, []).append(row)
		return rows_by_type

	def get_new_entries(self, rows):
		"""This penalty's rows as chain entries while it is being inserted. It is not in the
		database yet, so it sorts after any saved penalty of the same date."""
		occurrence_date = get_occurrence_date(self.penalty_occurence_time, self.penalty_issuance_time)
		return [
			frappe._dict(
				date=occurrence_date,
				creation=now_datetime(),
				penalty=self.name or "",
				idx=row.idx or 0,
				new_row=row,
			)
			for row in rows
		]


def get_occurrence_date(occurence_time, issuance_time):
	"""The date a penalty counts from: when it happened, else when it was issued."""
	return getdate(occurence_time or issuance_time or nowdate())


def get_counted_rows(employee, penalty_type):
	"""The saved rows the numbering counts: the employee's penalties of this type that are not
	rejected, including those issued before deduction moved to issuance (HR decision on HD 1993616).
	A penalty with neither an occurrence nor an issuance time cannot be placed and is left out."""
	Penalty, Details = DocType("Penalty"), DocType("Penalty Issuance Details")
	return (
		frappe.qb.from_(Details)
		.join(Penalty).on(Details.parent == Penalty.name)
		.select(
			Details.name.as_("row_name"),
			Details.idx,
			Details.occurence_number,
			Details.period_start_date,
			Details.period_lapse_date,
			Details.penalty_levied,
			Details.deduction,
			Penalty.name.as_("penalty"),
			Penalty.penalty_occurence_time,
			Penalty.penalty_issuance_time,
			Penalty.creation,
			Penalty.penalty_deduction,
			Penalty.deduction_not_applicable,
		)
		.where(
			(Details.parenttype == "Penalty")
			& (Details.penalty_type == penalty_type)
			& (Penalty.recipient_employee == employee)
			& (Penalty.workflow_state != "Penalty Rejected")
			& (Penalty.penalty_occurence_time.isnotnull() | Penalty.penalty_issuance_time.isnotnull())
		)
	).run(as_dict=True)


def number_occurrences(employee, penalty_type, new_entries=None):
	"""Every counted occurrence of the type for the employee, in date order, with its number and
	period. A period starts at the first occurrence and lapses a year later; the next occurrence
	after the lapse starts a new period at 1. Entry order breaks ties between equal dates."""
	entries = [
		frappe._dict(row, date=get_occurrence_date(row.penalty_occurence_time, row.penalty_issuance_time), new_row=None)
		for row in get_counted_rows(employee, penalty_type)
	]
	entries += new_entries or []
	entries.sort(key=lambda e: (e.date, get_datetime(e.creation), cstr(e.penalty), e.idx or 0))

	period_start = period_lapse = None
	occurrence = 0
	for entry in entries:
		if period_start and period_start <= entry.date <= period_lapse:
			occurrence += 1
		else:
			period_start, period_lapse, occurrence = entry.date, getdate(add_to_date(entry.date, years=1)), 1
		entry.occurrence = occurrence
		entry.period_start_date = period_start
		entry.period_lapse_date = period_lapse
	return entries


def renumber_occurrences(employee, penalty_type, new_entries=None, skip=None):
	"""Write the date order numbering to the saved rows that differ from it, and return the
	penalties whose deduction changed. These keep what they have: the penalty being inserted
	(skip), deducted penalties, those marked Deduction Not Applicable, those created before
	deduction moved to issuance, and any whose type has no row in the active matrix."""
	changed = set()
	matrix = {}
	since = get_datetime(DEDUCTION_AT_ISSUANCE_FROM)
	for entry in number_occurrences(employee, penalty_type, new_entries):
		if (
			entry.new_row
			or (skip and entry.penalty == skip)
			or entry.penalty_deduction
			or entry.deduction_not_applicable
			or get_datetime(entry.creation) < since
		):
			continue

		level = min(entry.occurrence, MAX_OCCURRENCE)
		if level not in matrix:
			matrix[level] = get_matrix_row(level, penalty_type)
		if not matrix[level]:
			continue
		levied, days = matrix[level]
		values = {
			"occurence_number": entry.occurrence,
			"period_start_date": entry.period_start_date,
			"period_lapse_date": entry.period_lapse_date,
			"penalty_levied": levied,
			"deduction": flt(days),
		}
		stored = {
			"occurence_number": entry.occurence_number,
			"period_start_date": getdate(entry.period_start_date) if entry.period_start_date else None,
			"period_lapse_date": getdate(entry.period_lapse_date) if entry.period_lapse_date else None,
			"penalty_levied": entry.penalty_levied or None,
			"deduction": flt(entry.deduction),
		}
		if {**values, "penalty_levied": levied or None} == stored:
			continue

		# Direct writes: no document events, versions, process triggers or notifications.
		frappe.db.set_value("Penalty Issuance Details", entry.row_name, values, update_modified=False)
		if flt(days) != flt(entry.deduction):
			changed.add(entry.penalty)
	return changed


def sync_ledger(penalties):
	from one_fm.legal.doctype.penalty_deduction_schedules.penalty_deduction_schedules import (
		sync_penalty_ledger_row,
	)

	for penalty in sorted(penalties):
		sync_penalty_ledger_row(penalty)


def get_penalty_levied(occurrence, penalty_type):
	return get_matrix_row(occurrence, penalty_type) or (None, 0)


def get_matrix_row(occurrence, penalty_type):
	"""(levied, days) for the occurrence from the active penalty matrix, or None if the type has no row."""
	Matrix, PenaltyList = DocType("Penalty Details"), DocType("Penalty List")
	levied_field, days_field = f"occurence_type{occurrence}", f"occurence{occurrence}"
	rows = (
		frappe.qb.from_(Matrix)
		.join(PenaltyList).on(Matrix.parent == PenaltyList.name)
		.select(Matrix[levied_field], Matrix[days_field])
		.where((PenaltyList.active == 1) & (Matrix.penalty_description_english == penalty_type))
		.limit(1)
	).run()
	return rows[0] if rows else None


@frappe.whitelist()
def get_permission_query_conditions(user):
	user_roles = frappe.get_roles(user)
	if user == "Administrator" or "Legal Manager" in user_roles:
		return ""
	else:
		employee = frappe.get_value("Employee", {"user_id": user}, ["name"])
		if "Penalty Recipient" in user_roles and "Penalty Issuer" in user_roles:
			condition = '`tabPenalty`.`issuer_employee`="{employee}" or `tabPenalty`.`recipient_employee`="{employee}"'.format(employee = employee)
		elif "Penalty Issuer" in user_roles:
			condition = '`tabPenalty`.`issuer_employee`="{employee}"'.format(employee = employee)
		elif "Penalty Recipient" in user_roles:
			condition = '`tabPenalty`.`recipient_employee`="{employee}"'.format(employee = employee)
		else:
			condition = ""
		return condition

def has_permission():
	user_roles = frappe.get_roles(frappe.session.user)
	if frappe.session.user == "Administrator" or "Legal Manager" in user_roles or "Penalty Recipient" in user_roles or "Penalty Issuer" in user_roles:
		# dont allow non Administrator user to view / edit Administrator user
		return True
