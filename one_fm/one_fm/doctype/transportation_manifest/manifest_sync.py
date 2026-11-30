# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

"""
Transportation Manifest sync utilities.

Contains the manifest detail upsert logic extracted for testability
and reuse across the schedule page backend and any future callers.
"""

from frappe.utils import to_timedelta


def _same_time(stored, new):
	"""True when two Time values are the same moment, however each is written.

	A Time column reads back as a timedelta (str() ``6:30:00``) while the computed value
	is ``06:30:00``, so a string compare re-saved unchanged manifests on every load.
	Midnight is a falsy timedelta, so blanks are tested by identity, not truthiness.
	"""
	blank = (None, "")
	if stored in blank or new in blank:
		return stored in blank and new in blank
	try:
		return to_timedelta(stored) == to_timedelta(new)
	except Exception:
		return str(stored) == str(new)


def _system_fields(row) -> tuple:
	"""The fields the sync owns, in a fixed order; scheduled_time last."""
	return (
		row.stop_name or "", row.stop_type or "", row.trip_name or "", row.employee_name or "",
		row.stop_id or "", row.trip_id or "", row.trip_time or "", row.scheduled_time,
	)


def _has_manual_state(row) -> bool:
	"""True when the row carries gate or compiler data: attendance, boarding, QOA, a
	reliever, a Rambo assignment or an ad hoc stop."""
	return bool(
		row.get("attendance_status")
		or row.get("boarding_time")
		or row.get("qoa_status")
		or row.get("qoa_reason")
		or row.get("requires_reliever")
		or row.get("reliever_employee")
		or row.get("rambo_assignment")
		or row.get("is_adhoc_stop")
	)


def _same_system_fields(before: tuple, after: tuple) -> bool:
	return before[:-1] == after[:-1] and _same_time(before[-1], after[-1])


def sync_manifest_details(manifest_doc, assignment_rows, emp_map, departure_of=None):
	"""Upsert child rows using compound key: (employee, trip_id, stop_id, employee_action).

	New employees/stops are appended. Existing rows have system fields refreshed
	while manual dispatcher fields (attendance, QOA, reliever) are preserved.
	A row that no longer belongs is removed: it was not recorded by this sync, its shipment
	is one this sync covers (so the card was read and the person is simply not on it any
	more - a seat swap, or the original back after relief), and nothing has marked it
	(attendance, boarding, QOA, reliever, Rambo, ad hoc stop). Anything else not in the
	plan, including a row of a shipment this sync did not look at, is left as-is.

	Args:
		manifest_doc: A Transportation Manifest document (new or existing).
		assignment_rows: The Route Plan Assignment records of this vehicle, read as rows.
		emp_map: Dict mapping card_id -> the card's riders, whichever way a leg of it
			travels. There used to be a second map for RETURN legs and nothing ever
			filled it, so every return row on a driver's manifest listed nobody while
			its card carried the people.
		departure_of: Optional callable(assignment_row) -> "HH:MM", the local time the
			bus leaves this row's camp; written to ``trip_time``.

	Returns:
		True if any rows were added, updated or removed.
	"""
	changed = False
	recorded = set()  # id(row) of every row this sync matched or inserted
	touched = {}  # id(row) -> (row, its system fields before this sync)

	# Build lookup index of existing rows by compound key.
	# For pre-existing rows with empty stop_id, derive it from stop_name + employee_action
	# to prevent duplicate inserts during the migration period.
	existing_index = {}
	# Secondary index for legacy rows with empty trip_id — keyed without trip_id
	legacy_index = {}

	for row in manifest_doc.transportation_manifest_details:
		if row.stop_id:
			stop_id_for_key = row.stop_id
		else:
			# Derive stop_id from existing data for backward compatibility
			direction = "RETURN" if row.employee_action == "Dropping Off" else "OUTBOUND"
			stop_id_for_key = f"{row.stop_name or ''}|{direction}"

		key = (row.employee or "", row.trip_id or "", stop_id_for_key, row.employee_action or "")
		existing_index[key] = row

		# Also index by (employee, stop_id, action) without trip_id for legacy matching
		if not row.trip_id:
			legacy_key = (row.employee or "", stop_id_for_key, row.employee_action or "")
			legacy_index[legacy_key] = row

	# Collect employees already serving as relievers to avoid creating duplicate rows
	# when a reliever is also listed in the route plan's employee map
	active_relievers = {
		row.reliever_employee
		for row in manifest_doc.transportation_manifest_details
		if row.reliever_employee
	}

	for a_row in assignment_rows:
		direction = a_row.direction
		emps = emp_map.get(a_row.card_id, [])
		# What this rider does at the PICKUP CAMP - an outward rider boards there, a
		# return rider is dropped there - which is what the attendance-check lock keys
		# off. What happens at the STOP is the opposite, and is not duplicated here: the
		# Route Plan Assignment records it as `action_type`, and the sheet reads it from
		# there so the plan stays the single answer (WI-002171 AC 3.5).
		action = "Dropping Off" if direction == "RETURN" else "Boarding"
		stop_id_val = f"{a_row.stop_location or ''}|{direction}"
		trip_time = (departure_of(a_row) if departure_of else None) or ""

		for emp in emps:
			emp_id = emp.get("id")
			if not emp_id:
				continue

			# Skip employees already serving as relievers on another row
			# to avoid creating duplicate manifest entries
			if emp_id in active_relievers:
				continue

			# Parse scheduled time from ISO timestamp
			# The stop's scheduled ARRIVAL, which is what the forward cascade calculates
			# and what a driver reads (WI-002151). The row's end_time is when the bus
			# reaches this leg's stop, whichever way its riders travel - taking start_time
			# for an outward leg printed its departure instead. Converted out of the UTC
			# the row stores into the site's own clock.
			from one_fm.one_fm.page.transportation_schedule.transportation_schedule import (
				_local_seconds,
				_time_field,
			)

			time_str = _time_field(_local_seconds(a_row.end_time))

			key = (emp_id, a_row.trip_group or "", stop_id_val, action)
			legacy_key = (emp_id, stop_id_val, action)

			# Primary lookup: full compound key
			matched_row = existing_index.get(key)

			# Fallback: legacy rows with empty trip_id
			if not matched_row and legacy_key in legacy_index:
				matched_row = legacy_index[legacy_key]

			if matched_row:
				# UPDATE: refresh system fields, preserve manual fields
				row = matched_row
				new_stop_name = a_row.stop_location or ""
				new_stop_type = "Return" if direction == "RETURN" else "Pick Up"
				new_trip_name = a_row.trip_name or ""
				new_emp_name = emp.get("name", "")

				recorded.add(id(row))
				# Compared once all rows are applied: two plan rows can share a key (a Mixed
				# run's two legs) and write the row in turn, ending where it started.
				touched.setdefault(id(row), (row, _system_fields(row)))

				row.stop_name = new_stop_name
				row.stop_type = new_stop_type
				row.scheduled_time = time_str
				row.trip_name = new_trip_name
				row.employee_name = new_emp_name
				if departure_of:
					row.trip_time = trip_time
				# Backfill stop_id for pre-existing rows
				if not row.stop_id or row.stop_id != stop_id_val:
					row.stop_id = stop_id_val
				# Backfill trip_id for legacy rows
				if not row.trip_id and (a_row.trip_group or ""):
					row.trip_id = a_row.trip_group
				# DO NOT touch: attendance_status, qoa_status, qoa_reason,
				#               requires_reliever, reliever_employee
			else:
				# INSERT: new child row
				new_row = manifest_doc.append("transportation_manifest_details", {
					"stop_name": a_row.stop_location or "",
					"employee": emp_id,
					"employee_name": emp.get("name", ""),
					"trip_id": a_row.trip_group or "",
					"trip_name": a_row.trip_name or "",
					"stop_id": stop_id_val,
					"stop_type": "Return" if direction == "RETURN" else "Pick Up",
					"employee_action": action,
					"scheduled_time": time_str,
					"trip_time": trip_time,
					"requires_reliever": 0,
				})
				recorded.add(id(new_row))
				changed = True

	# Stale rows: the shipment was synced, nobody in this sync stands on the row, and no
	# manual state is on it. Without this the absent employee kept a seat on the driver's
	# manifest next to the reliever (and the reliever stayed after the relief ended).
	synced_shipments = {
		getattr(a_row, "transportation_shipment", None) for a_row in assignment_rows
	}
	synced_shipments.discard(None)
	synced_shipments.discard("")
	for row in list(manifest_doc.transportation_manifest_details):
		if (
			id(row) not in recorded
			and row.get("transportation_shipment") in synced_shipments
			and not _has_manual_state(row)
		):
			touched.pop(id(row), None)
			manifest_doc.remove(row)
			changed = True

	for row, before in touched.values():
		if not _same_system_fields(before, _system_fields(row)):
			changed = True

	return changed
