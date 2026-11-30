# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt
"""Who is actually on the bus on a given day.

The shipment generator builds its cards from today's Working Employee Schedule rows. Those
still need two corrections: somebody is on leave, somebody else is covering for them.

How leave shows up in this system, confirmed against the live data rather than assumed:

* Approving a Leave Application DELETES the employee's Employee Schedule rows for the
  range and their Shift Assignments (the "Apply Approved Leave Updates" Server Script),
  then marks Attendance ``On Leave``.
* So there is no "Annual Leave" row on the roster to look for - the row is gone. The
  date-ranged source of truth is the **Leave Application** itself.
* The employee stays ``Active`` with their ``shift`` field intact, which is why they kept
  appearing on transportation cards while away. Six employees were in exactly that state
  on the day this was written.

Relievers are the other half. An ``Employee Schedule`` row with ``is_relieving_schedule``
carries the shift its owner is covering that day and points at the schedule of the person
being covered (2,315 of 2,329 back-links intact). Note that in practice these cover a
**Day Off**, not leave - a reliever has never been linked to a leave-covered schedule,
because the leave flow deletes the schedule they would have pointed at. Both are the same
thing to a bus: a person on today's run who is not on the master allocation.

The overlay is deliberately date-driven and stateless. Nothing is stored, so when a leave
range ends the absent employee simply reappears and their reliever stops being resolved -
which is AC3's "automatic expiration and master plan reversion" with no expiry job to run.
"""

from datetime import timedelta

import frappe
from frappe.utils import getdate


def absent_employees(on_date=None, employee_ids=None) -> dict:
	"""``{employee: (from_date, to_date)}`` for approved leave covering ``on_date``.

	Read off Leave Application because that is the only place the RANGE survives: the
	roster rows inside it are deleted on approval, and Attendance records the days one at
	a time without the span the tooltip needs.
	"""
	on_date = getdate(on_date or frappe.utils.today())

	filters = [
		["docstatus", "=", 1],
		["status", "=", "Approved"],
		["from_date", "<=", on_date],
		["to_date", ">=", on_date],
	]
	if employee_ids is not None:
		if not employee_ids:
			return {}
		filters.append(["employee", "in", list(employee_ids)])

	return {
		row.employee: (row.from_date, row.to_date)
		for row in frappe.get_all(
			"Leave Application",
			filters=filters,
			fields=["employee", "from_date", "to_date"],
			# A longer span wins when two overlap, so the tooltip names the absence the
			# operator is most likely asking about.
			order_by="to_date asc",
		)
	}


def relieving_assignments(on_date=None, shift_names=None) -> dict:
	"""``{employee: {...}}`` for people whose schedule has them relieving on ``on_date``.

	``shift`` is the post they are covering that day, which is what decides the bus they
	ride - not the shift on their own Employee record.
	"""
	on_date = getdate(on_date or frappe.utils.today())

	filters = {"date": on_date, "is_relieving_schedule": 1}
	if shift_names is not None:
		if not shift_names:
			return {}
		filters["shift"] = ["in", list(shift_names)]

	rows = frappe.get_all(
		"Employee Schedule",
		filters=filters,
		fields=["employee", "employee_name", "shift",
				"relieving_employee_schedule", "employee_availability"],
	)
	# Only somebody actually working is on the bus; a relieving row marked Day Off is a
	# scheduling artefact, not a passenger.
	rows = [r for r in rows if r.shift and r.employee_availability == "Working"]

	covered = _covered_employees([r.relieving_employee_schedule for r in rows]) if rows else {}

	overlay = {}
	for row in rows:
		original = covered.get(row.relieving_employee_schedule) or {}
		# A cover whose covered row is Working again is stale: the absence it stood in
		# for is over (or was never real), so the original rides under their own name
		# and nothing is marked. A MISSING covered row is the dangling case and stays.
		if original.get("employee_availability") == "Working":
			continue
		overlay[row.employee] = {
			"shift": row.shift,
			"relieving_employee": original.get("employee"),
			"relieving_employee_name": original.get("employee_name"),
			# Why the person being covered is away. Usually "Day Off"; a leave span, when
			# there is one, is filled in by reliever_context below.
			"absence_reason": original.get("employee_availability"),
		}

	# Annual-leave relievers are a second read: they carry no relieving-schedule back-link,
	# only the Leave Application they cover. A relieving-schedule row wins on duplicates.
	for employee, data in _annual_leave_relievers(on_date, shift_names).items():
		overlay.setdefault(employee, data)
	return overlay


def _annual_leave_relievers(on_date, shift_names=None) -> dict:
	"""``{employee: {...}}`` for people working a post because its owner is on annual leave.

	The covered person and the span come from the Leave Application the schedule row points
	at, and only while that leave still covers ``on_date`` - once it ends the reliever stops
	being resolved.
	"""
	filters = {
		"date": on_date,
		"is_annual_leave_reliever": 1,
		"employee_availability": "Working",
	}
	if shift_names is not None:
		if not shift_names:
			return {}
		filters["shift"] = ["in", list(shift_names)]

	rows = [
		r for r in frappe.get_all(
			"Employee Schedule",
			filters=filters,
			fields=["employee", "employee_name", "shift", "leave_application"],
		)
		if r.shift and r.leave_application
	]
	if not rows:
		return {}

	applications = {
		app.name: app
		for app in frappe.get_all(
			"Leave Application",
			filters={
				"name": ["in", list({r.leave_application for r in rows})],
				"docstatus": 1,
				"status": "Approved",
				"from_date": ["<=", on_date],
				"to_date": [">=", on_date],
			},
			fields=["name", "employee", "employee_name", "leave_type", "from_date", "to_date"],
		)
	}

	result = {}
	for row in rows:
		app = applications.get(row.leave_application)
		if not app or app.employee == row.employee:
			continue
		result[row.employee] = {
			"shift": row.shift,
			"relieving_employee": app.employee,
			"relieving_employee_name": app.employee_name,
			"absence_reason": app.leave_type or "Leave",
			"leave_from": app.from_date,
			"leave_to": app.to_date,
		}
	return result


def _covered_employees(schedule_names) -> dict:
	"""``{schedule: {employee, employee_name, employee_availability}}`` for the covered rows.

	A back-link can dangle - the covered schedule is deleted when the absence turns out to
	be leave - so a missing row is normal and simply leaves the reliever untagged rather
	than dropping them from the bus.
	"""
	names = [name for name in schedule_names if name]
	if not names:
		return {}

	return {
		row.name: row
		for row in frappe.get_all(
			"Employee Schedule",
			filters={"name": ["in", names]},
			fields=["name", "employee", "employee_name", "employee_availability"],
		)
	}


def reliever_context(on_date=None, shift_names=None) -> dict:
	"""The relieving overlay with the covered person's leave span filled in.

	Used to stamp the RELIEVER tag and its tooltip onto the card's roster rows (AC2).
	"""
	overlay = relieving_assignments(on_date, shift_names)
	if not overlay:
		return {}

	covered_ids = {
		data["relieving_employee"] for data in overlay.values() if data.get("relieving_employee")
	}
	spans = absent_employees(on_date, covered_ids) if covered_ids else {}

	for data in overlay.values():
		# Annual-leave entries already carry their own span and leave type.
		if data.get("leave_from"):
			continue
		span = spans.get(data.get("relieving_employee"))
		data["leave_from"], data["leave_to"] = span or (None, None)
		if span:
			# Away on approved leave, whatever the covered schedule row said.
			data["absence_reason"] = "Leave"

	# A cover with no Leave Application behind it (a Day Off cover) still has dates: the
	# run of days the reliever is scheduled in the seat. A Leave Application span, where
	# there is one, stays as it is.
	undated = {
		(employee, data["relieving_employee"])
		for employee, data in overlay.items()
		if not data.get("leave_from") and data.get("relieving_employee")
	}
	if undated:
		relief = _relief_spans(on_date, undated)
		for employee, data in overlay.items():
			span = relief.get((employee, data.get("relieving_employee")))
			if span and not data.get("leave_from"):
				data["leave_from"], data["leave_to"] = span
	return overlay


# How far either side of the day a relief run is followed. A run longer than this is
# reported as ending at the edge of the window rather than costing an unbounded read.
_RELIEF_WINDOW_DAYS = 60


def _relief_spans(on_date, pairs) -> dict:
	"""``{(reliever, covered): (first_day, last_day)}`` of the relief run containing ``on_date``.

	A Day Off cover has no Leave Application, so its dates come off the roster: the
	unbroken run of consecutive days on which the reliever is scheduled Working against
	the covered employee's schedule. Extending the absence adds days to the run, so the
	end date follows it with nothing stored. A pair with no row for ``on_date`` is absent
	from the result.
	"""
	on_date = getdate(on_date or frappe.utils.today())
	pairs = set(pairs)
	if not pairs:
		return {}

	rows = frappe.get_all(
		"Employee Schedule",
		filters={
			"employee": ["in", list({reliever for reliever, _covered in pairs})],
			"is_relieving_schedule": 1,
			"employee_availability": "Working",
			"date": [
				"between",
				[
					frappe.utils.add_days(on_date, -_RELIEF_WINDOW_DAYS),
					frappe.utils.add_days(on_date, _RELIEF_WINDOW_DAYS),
				],
			],
		},
		fields=["employee", "date", "relieving_employee_schedule"],
	)
	covered = _covered_employees([r.relieving_employee_schedule for r in rows]) if rows else {}

	days = {}
	for row in rows:
		original = covered.get(row.relieving_employee_schedule) or {}
		pair = (row.employee, original.get("employee"))
		# A covered row that is Working again is a stale cover, not a relief day.
		if pair in pairs and original.get("employee_availability") != "Working":
			days.setdefault(pair, set()).add(getdate(row.date))

	one_day = timedelta(days=1)
	spans = {}
	for pair, dates in days.items():
		if on_date not in dates:
			continue
		first = last = on_date
		while first - one_day in dates:
			first -= one_day
		while last + one_day in dates:
			last += one_day
		spans[pair] = (first, last)
	return spans


def apply_to_shift_map(emp_shift_map: dict, on_date=None, covers=None) -> dict:
	"""Rewrite ``{employee: shift}`` into the people actually travelling on ``on_date``.

	Three moves, in this order:

	1. Anyone on approved leave comes OUT, in case a Working row survived the approval.
	2. Anyone BEING relieved comes out too. Leave is not the only reason somebody is away
	   - in practice it is hardly ever the reason, because the leave flow deletes the
	   schedule a reliever would point at, so relief here is almost always against a Day
	   Off. Without this, the reliever was added while the person they are standing in for
	   stayed on the card, and the seat was counted twice: on the live plan that was 16
	   people riding a bus on their day off, none of whom any other rule would remove.
	3. Anyone relieving that day goes IN, filed under the shift they are COVERING rather
	   than their own - the whole point is that they are on a different run today.

	This function only decides WHO travels and under which shift. Which card the reliever
	lands on is the caller's call, and for the seat swap it is the covered person's: pass
	``covers`` (a dict) and it is filled with ``{reliever: covered employee}`` for every
	reliever whose back-link names somebody, so the caller can seat the reliever on the
	card of the person they stand in for - the same card, the same headcount - rather
	than raising a second card from the reliever's own camp. A reliever whose back-link
	dangles has nobody to be seated with and is not in ``covers``.

	Returns a new mapping; the caller's is not modified.
	"""
	resolved = dict(emp_shift_map)

	for employee in absent_employees(on_date, set(resolved)):
		resolved.pop(employee, None)

	for employee, data in relieving_assignments(on_date).items():
		covered = data.get("relieving_employee")
		if covered:
			# The back-link can dangle (_covered_employees explains when), and then there
			# is nobody named to take off - the reliever still boards, which is the safe
			# way round: an extra seat beats a missing passenger.
			resolved.pop(covered, None)
			if covers is not None:
				covers[employee] = covered
		resolved[employee] = data["shift"]

	return resolved
