# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

"""Read-only day figures for the manifest page: camp counters, project breakdown and trip rows.

Every figure is derived from the Transportation Manifest Details rows in scope on each
call. Scope is the rows that carry a pickup_accommodation, narrowed to one camp when asked.
Nothing here takes a view argument, so Vehicle view and Trip time view read the same rows.
"""

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.utils import cint, flt, get_time, getdate, today

from one_fm.one_fm.doctype.transportation_manifest.manifest_sheet import _accommodation_labels

BOARDING = "Boarding"
PRESENT = "Present"
QOA_FAIL = "Fail"


def _clock(value) -> str:
	"""HH:MM for a time value, empty when there is none."""
	return get_time(value).strftime("%H:%M") if value else ""


def _departure_key(row) -> tuple:
	return (row.trip_id or "", _clock(row.trip_time))


def _stop_key(row) -> tuple:
	return (row.manifest, row.trip_id or "", cint(row.stop_sequence))


def _is_locked(stop_key, active_maps) -> bool:
	manifest, trip_id, stop_sequence = stop_key
	return stop_sequence < cint(active_maps.get(manifest, {}).get(trip_id))


def compute_counters(rows, active_maps) -> dict:
	"""The tile figures for the rows in scope; ``active_maps`` is {manifest: {trip_id: active stop}}."""
	legs = [row for row in rows if row.employee_action == BOARDING]
	stops = {_stop_key(row) for row in rows}
	return {
		"staff": len({row.employee for row in rows if row.employee}),
		"departures": len({_departure_key(row) for row in rows}),
		"boarding": len(legs),
		"checked_in": sum(1 for row in legs if row.attendance_status == PRESENT),
		"qoa_failed": sum(1 for row in legs if row.qoa_status == QOA_FAIL),
		"stops_total": len(stops),
		"stops_locked": sum(1 for stop in stops if _is_locked(stop, active_maps)),
	}


def _camp_label(labels, accommodation) -> str:
	return labels.get(accommodation) or accommodation or ""


def compute_project_breakdown(rows, labels) -> dict:
	"""Staff per project, largest first, with each project's share of the total staff."""
	rows = [row for row in rows if row.employee_action == BOARDING]
	total = len({row.employee for row in rows if row.employee})
	by_project = {}
	for row in rows:
		by_project.setdefault(row.project or "", []).append(row)

	projects = []
	for project, group in by_project.items():
		staff = len({row.employee for row in group if row.employee})
		projects.append({
			"project": project,
			"label": project or _("Unassigned"),
			"staff": staff,
			"share": flt(staff * 100 / total, 1) if total else 0,
			"sites": len({row.operations_site for row in group if row.operations_site}),
			"departures": len({_departure_key(row) for row in group}),
			"camps": sorted({_camp_label(labels, row.pickup_accommodation) for row in group}),
		})
	projects.sort(key=lambda p: (-p["staff"], p["label"]))
	return {"total_staff": total, "project_count": len(projects), "projects": projects}


def compute_trip_rows(rows, labels) -> list:
	"""One row per camp, trip departure, stop and site, earliest departure first."""
	groups = {}
	for row in (row for row in rows if row.employee_action == BOARDING):
		key = (
			row.pickup_accommodation, row.manifest, row.trip_id or "", _clock(row.trip_time),
			cint(row.stop_sequence), row.operations_site or "",
		)
		groups.setdefault(key, []).append(row)

	result = []
	for (accommodation, manifest, trip_id, departure, stop_sequence, site), group in groups.items():
		arrivals = sorted(_clock(row.scheduled_time) for row in group if row.scheduled_time)
		result.append({
			"accommodation": accommodation,
			"camp_label": _camp_label(labels, accommodation),
			"manifest": manifest,
			"trip_id": trip_id,
			"trip_name": group[0].trip_name or trip_id,
			"vehicle_no": group[0].vehicle_no,
			"departure_time": departure,
			"arrival_time": arrivals[0] if arrivals else "",
			"stop_sequence": stop_sequence,
			"site": site,
			"staff": len({row.employee for row in group if row.employee}),
			"checked_in": sum(1 for row in group if row.attendance_status == PRESENT),
		})
	result.sort(key=lambda r: (r["departure_time"], r["camp_label"], r["trip_name"], r["stop_sequence"]))
	return result


def compute_rail(rows, labels) -> list:
	"""One entry per camp, vehicle and trip departure, each naming its camp."""
	entries = {}
	for row in rows:
		key = (row.pickup_accommodation, row.manifest, *_departure_key(row))
		entry = entries.setdefault(key, {
			"accommodation": row.pickup_accommodation,
			"camp_label": _camp_label(labels, row.pickup_accommodation),
			"manifest": row.manifest,
			"vehicle_no": row.vehicle_no,
			"trip_id": row.trip_id or "",
			"trip_name": row.trip_name or row.trip_id or "",
			"departure_time": _clock(row.trip_time),
			"boarding": 0,
			"checked_in": 0,
		})
		if row.employee_action == BOARDING:
			entry["boarding"] += 1
			entry["checked_in"] += int(row.attendance_status == PRESENT)
	return sorted(
		entries.values(),
		key=lambda e: (e["departure_time"], e["camp_label"], e["vehicle_no"] or "", e["trip_name"]),
	)


def _scope_rows(accommodation, schedule_date) -> list:
	Manifest = DocType("Transportation Manifest")
	Detail = DocType("Transportation Manifest Details")
	query = (
		frappe.qb.from_(Detail)
		.join(Manifest).on(Detail.parent == Manifest.name)
		.select(
			Detail.employee, Detail.employee_action, Detail.trip_id, Detail.trip_name,
			Detail.trip_time, Detail.scheduled_time, Detail.stop_sequence,
			Detail.pickup_accommodation, Detail.attendance_status, Detail.qoa_status,
			Detail.project, Detail.operations_site,
			Manifest.name.as_("manifest"), Manifest.vehicle_no,
		)
		.where(Detail.parenttype == "Transportation Manifest")
		.where(Manifest.schedule_date == getdate(schedule_date or today()))
		.where(Manifest.docstatus < 2)
		.where(Detail.pickup_accommodation.isnotnull())
		.where(Detail.pickup_accommodation != "")
	)
	if accommodation:
		query = query.where(Detail.pickup_accommodation == accommodation)
	return query.run(as_dict=True)


def _active_stop_maps(manifests) -> dict:
	"""{manifest: {trip_id: active stop}} read through the controller so legacy pointers resolve."""
	maps = {}
	for name in manifests:
		doc = frappe.get_doc("Transportation Manifest", name)
		doc.check_permission("read")
		maps[name] = doc.active_stop_map()
	return maps


def _definitions() -> dict:
	return {
		"staff": _("Distinct employees on the manifest rows in scope."),
		"departures": _("A distinct trip plus departure time, so one trip running twice counts twice."),
		"boarding": _("Employee legs at site stops, excluding the camp departure row, so nobody is counted twice."),
		"checked_in": _("Those same legs where attendance is Present, out of the Boarding figure."),
		"qoa_failed": _("Legs where QOA status is Fail."),
		"stops_locked": _("Locked stops out of total stops in scope."),
	}


@frappe.whitelist()
def get_day_summary(accommodation: str | None = None, schedule_date: str | None = None) -> dict:
	"""Counters, onboarding breakdown and rail for one camp, or every camp when none is given.

	Shape: ``{schedule_date, accommodation, is_empty, counters, definitions, per_camp, rail,
	onboarding: {total_staff, project_count, show_camp_column, projects}}``. A camp with no
	rows returns zero counters and ``is_empty`` true.
	"""
	frappe.has_permission("Transportation Manifest", "read", throw=True)
	rows = _scope_rows(accommodation, schedule_date)
	labels = _accommodation_labels(list({row.pickup_accommodation for row in rows}))
	active_maps = _active_stop_maps({row.manifest for row in rows})

	per_camp = []
	if not accommodation:
		for camp in sorted({row.pickup_accommodation for row in rows}, key=lambda c: _camp_label(labels, c)):
			camp_rows = [row for row in rows if row.pickup_accommodation == camp]
			per_camp.append({
				"accommodation": camp,
				"camp_label": _camp_label(labels, camp),
				"counters": compute_counters(camp_rows, active_maps),
			})

	return {
		"schedule_date": str(getdate(schedule_date or today())),
		"accommodation": accommodation or None,
		"is_empty": not rows,
		"counters": compute_counters(rows, active_maps),
		"definitions": _definitions(),
		"per_camp": per_camp,
		"rail": compute_rail(rows, labels),
		"onboarding": {
			**compute_project_breakdown(rows, labels),
			"show_camp_column": not accommodation,
		},
	}


@frappe.whitelist()
def get_project_trip_rows(
	project: str, accommodation: str | None = None, schedule_date: str | None = None
) -> dict:
	"""The trip departure and stop rows behind one project's staff count.

	Shape: ``{project, total_staff, show_camp_column, rows: [{accommodation, camp_label,
	manifest, trip_id, trip_name, vehicle_no, departure_time, arrival_time, stop_sequence,
	site, staff, checked_in}]}``. ``project`` is blank for staff with no project.
	"""
	frappe.has_permission("Transportation Manifest", "read", throw=True)
	rows = [row for row in _scope_rows(accommodation, schedule_date) if (row.project or "") == project]
	labels = _accommodation_labels(list({row.pickup_accommodation for row in rows}))
	return {
		"project": project,
		"total_staff": len({row.employee for row in rows if row.employee and row.employee_action == BOARDING}),
		"show_camp_column": not accommodation,
		"rows": compute_trip_rows(rows, labels),
	}
