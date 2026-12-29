# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

"""Read-only staff directory of one manifest day, for the page's search, day view and phone control."""

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.utils import cint, getdate, today

from one_fm.one_fm.doctype.transportation_manifest.manifest_day import (
	_active_stop_maps,
	_clock,
	_is_locked,
	_stop_key,
)
from one_fm.one_fm.doctype.transportation_manifest.manifest_sheet import _accommodation_labels
from one_fm.operations.doctype.operations_shift.operations_shift import get_shift_supervisor


@frappe.whitelist()
def get_day_people(schedule_date: str | None = None) -> dict:
	"""``{people: [...]}`` for one date, each person with every manifest row as a leg in time order."""
	frappe.has_permission("Transportation Manifest", "read", throw=True)
	date = getdate(schedule_date or today())
	rows = _day_rows(date)
	labels = _accommodation_labels(list({row.pickup_accommodation for row in rows if row.pickup_accommodation}))
	active_maps = _active_stop_maps({row.manifest for row in rows})
	employees = _employees({row.employee for row in rows} | {row.reliever_employee for row in rows})
	supervisors = _supervisors({row.operations_shift for row in rows if row.operations_shift}, date)
	return {"people": build_people(rows, employees, supervisors, labels, active_maps)}


def build_people(rows, employees, supervisors, labels, active_maps) -> list:
	"""One entry per employee; ``supervisors`` is {shift: {name, role, mobile}}."""
	people = {}
	for row in sorted(rows, key=lambda r: (_clock(r.scheduled_time) or _clock(r.trip_time), cint(r.stop_sequence))):
		if not row.employee:
			continue
		employee = employees.get(row.employee) or {}
		person = people.setdefault(row.employee, {
			"employee": row.employee,
			"name": row.employee_name or employee.get("employee_name") or row.employee,
			"mobile": employee.get("cell_number") or "",
			"legs": [],
		})
		reliever = employees.get(row.reliever_employee) or {}
		person["legs"].append({
			"row_id": row.name,
			"project": row.project or "",
			"site": row.operations_site or "",
			"role": row.operations_role or "",
			"shift": row.operations_shift or "",
			"supervisor": supervisors.get(row.operations_shift),
			"accommodation": row.pickup_accommodation or "",
			"camp_label": labels.get(row.pickup_accommodation) or row.pickup_accommodation or "",
			"trip_name": row.trip_name or row.trip_id or "",
			"departure": _clock(row.trip_time),
			"arrival": _clock(row.scheduled_time),
			"stop_sequence": cint(row.stop_sequence),
			"vehicle_no": row.vehicle_no or "",
			"manifest": row.manifest,
			"attendance": row.attendance_status or "",
			"qoa": row.qoa_status or "",
			"requires_reliever": cint(row.requires_reliever),
			"locked": _is_locked(_stop_key(row), active_maps),
			"reliever": {
				"name": reliever.get("employee_name") or row.reliever_employee,
				"mobile": reliever.get("cell_number") or "",
			} if row.reliever_employee else None,
		})
	return sorted(people.values(), key=lambda p: p["name"])


def _day_rows(date) -> list:
	Manifest = DocType("Transportation Manifest")
	Detail = DocType("Transportation Manifest Details")
	return (
		frappe.qb.from_(Detail)
		.join(Manifest).on(Detail.parent == Manifest.name)
		.select(
			Detail.name, Detail.employee, Detail.employee_name, Detail.project, Detail.operations_site,
			Detail.operations_role, Detail.operations_shift, Detail.pickup_accommodation, Detail.trip_id,
			Detail.trip_name, Detail.trip_time, Detail.scheduled_time, Detail.stop_sequence,
			Detail.attendance_status, Detail.qoa_status, Detail.requires_reliever, Detail.reliever_employee,
			Manifest.name.as_("manifest"), Manifest.vehicle_no,
		)
		.where(Detail.parenttype == "Transportation Manifest")
		.where(Manifest.schedule_date == date)
		.where(Manifest.docstatus < 2)
	).run(as_dict=True)


def _employees(names) -> dict:
	names = sorted(name for name in names if name)
	if not names:
		return {}
	return {
		employee.name: employee
		for employee in frappe.get_all(
			"Employee",
			filters={"name": ["in", names]},
			fields=["name", "employee_name", "cell_number", "designation"],
		)
	}


def _supervisors(shifts, date) -> dict:
	"""{shift: {name, role, mobile}} from the shift's supervisor table, else its supervisor field."""
	by_shift = {
		shift: get_shift_supervisor(shift, date) or frappe.db.get_value("Operations Shift", shift, "supervisor")
		for shift in shifts
	}
	employees = _employees(set(by_shift.values()))
	return {
		shift: {
			"name": employees[employee].employee_name,
			"role": employees[employee].designation or _("Shift Supervisor"),
			"mobile": employees[employee].cell_number or "",
		}
		for shift, employee in by_shift.items()
		if employee in employees
	}
