# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt
"""Materialize standing Transportation Shipment records from Operations Shift route data.

This is the backend replacement for the on-the-fly card generation that used to
live in the Transportation Schedule page. It reuses the same demand model
(get_grouped_employees_by_accommodation) and the same Direct/OSM/OLM routing
resolution, but persists the result as Transportation Shipment documents so the
canvas can render cards from durable records.

Records are standing (not per-day): a run refreshes the roster of still-Unassigned
shipments, inserts records for new demand, and prunes Unassigned shipments whose
demand has disappeared. Assigned shipments are never touched.
"""

import frappe
from frappe import _
from frappe.utils import add_days, escape_html, get_datetime, get_time, getdate, today

from one_fm.one_fm.doctype.transportation_shipment.transportation_shipment import (
	driver_employees,
	release_split_lineage,
)
from one_fm.one_fm.doctype.transportation_shipment.roster_overlay import (
	absent_employees,
	reliever_context,
)
from one_fm.one_fm.page.transportation_schedule.transportation_schedule import (
	get_coords,
	get_grouped_employees_by_accommodation,
)

# Identity prefix so shift-generated records never collide with Trip Request ones.
GEN_PREFIX = "OPS"
# Identity prefix for shipments split out of a single Trip Request by camp.
TRQ_PREFIX = "TRQ"
TRIP_REQUEST = "Trip Request"
# Retention-based card conversion (MA-10) is a Company Fleet concern only; other
# transportation methods are handled off the fleet scheduling canvas.
COMPANY_FLEET = "Company Fleet"
MAHBOULA_LABELS = {"Mahboula 3", "Mahboula 12", "Mahboula 13", "Mahboula 15"}
# Who may refresh the shipment cards from the canvas.
GENERATE_ROLES = ("System Manager", "Transportation Manager", "Transportation Supervisor")
GENERATION_SAVEPOINT = "transportation_shipment_generation"
# The canvas button runs generation in the background: a run takes minutes, longer
# than a web request may last.
GENERATION_JOB_ID = "transportation_shipment_generation"
GENERATION_RUN_KEY = "transportation_shipment_generation_run"
GENERATION_RESULT_KEY = "transportation_shipment_generation_result"
GENERATION_TIMEOUT = 1800


def build_demand_descriptors(nested_map: dict, skipped: dict | None = None) -> list:
	"""Turn the accommodation->shift->employees map into round-trip demand descriptors.

	Returns a list of base demands (one per Direct/OSM/OLM grouping) with the
	going roster and a cross-referenced return roster attached. Direction-specific
	records are expanded later in generate_transportation_shipments().

	``skipped`` collects ``{employee: reason}`` for every rider no demand is built for.
	"""
	def skip(emp_ids, reason):
		if skipped is not None:
			for emp in emp_ids:
				skipped[emp] = reason

	if not nested_map:
		return []

	# drivers are working the run, not riding it. Taken out here, before any
	# routing decision, so no arrangement downstream can put one on a card and no
	# headcount counts a seat the driver was never going to sit in.
	nested_map = _without_drivers(nested_map)
	if not nested_map:
		return []

	# ── Batch employee labels ──
	all_emp_ids = set()
	for acc_data in nested_map.values():
		for emp_list in acc_data["shifts"].values():
			all_emp_ids.update(emp_list)

	emp_name_map = {}
	if all_emp_ids:
		for e in frappe.get_all(
			"Employee",
			filters={"name": ["in", list(all_emp_ids)]},
			fields=["name", "employee_name", "cell_number", "site"],
		):
			emp_name_map[e.name] = e

	def emp_obj(emp_id):
		info = emp_name_map.get(emp_id)
		return {
			"id": emp_id,
			"name": (info.employee_name if info else emp_id) or emp_id,
			"mobile": (info.cell_number if info else "") or "",
			"site": (info.site if info else None),
		}

	# ── Batch shift docs ──
	all_shift_names = set()
	for acc_data in nested_map.values():
		all_shift_names.update(acc_data["shifts"].keys())

	shift_doc_map = {}
	if all_shift_names:
		for s in frappe.get_all(
			"Operations Shift",
			filters={"name": ["in", list(all_shift_names)]},
			fields=["name", "site", "start_time", "end_time", "expected_arrival_time_at_site"],
		):
			shift_doc_map[s.name] = s

	# ── Batch site locations ──
	all_sites = list({s.site for s in shift_doc_map.values() if s.site})
	site_location_map = {}
	if all_sites:
		for row in frappe.get_all(
			"Operations Site",
			filters={"name": ["in", all_sites]},
			fields=["name", "site_location"],
		):
			site_location_map[row.name] = row.site_location or row.name

	# ── OSM stop locations per site ──
	osm_by_site = {}
	if all_sites:
		osm_records = frappe.get_all(
			"Site Transport Stop Location",
			filters={"site_arrangement": "One Site Many Locations", "site": ["in", all_sites]},
			fields=["name", "site"],
		)
		if osm_records:
			osm_site_lookup = {r.name: r.site for r in osm_records}
			for child in frappe.get_all(
				"Site To Location Mapping",
				filters={"parent": ["in", [r.name for r in osm_records]]},
				fields=["parent", "location"],
			):
				site = osm_site_lookup.get(child.parent)
				if site and child.location:
					osm_by_site.setdefault(site, []).append(child.location)

	# ── OLM parents per site ──
	olm_by_site = {}
	olm_doc_map = {}
	if all_sites:
		olm_child_rows = frappe.get_all(
			"Location To Site Mapping",
			filters={"parenttype": "Site Transport Stop Location", "sites": ["in", all_sites]},
			fields=["parent", "sites"],
		)
		olm_parent_names = set()
		for child in olm_child_rows:
			olm_by_site.setdefault(child.sites, []).append(child.parent)
			olm_parent_names.add(child.parent)
		if olm_parent_names:
			for doc in frappe.get_all(
				"Site Transport Stop Location",
				filters={"name": ["in", list(olm_parent_names)], "site_arrangement": "One Location Many Sites"},
				fields=["name", "transport_stop_location"],
			):
				olm_doc_map[doc.name] = doc

	# ── Build base demands per accommodation ──
	demands = []

	for acc_name, acc_data in nested_map.items():
		lookup_id = acc_data["lookup_id"]
		if not get_coords("Accommodation", lookup_id):
			for emp_list in acc_data["shifts"].values():
				skip(emp_list, _("No stop location: camp {0} transport stop has no coordinates").format(lookup_id))
			continue

		olm_groups = {}

		for shift_name, employee_list in acc_data["shifts"].items():
			shift_doc = shift_doc_map.get(shift_name)
			if not shift_doc:
				skip(employee_list, _("Shift {0} not found").format(shift_name))
				continue

			operations_site = shift_doc.site
			headcount = len(employee_list)
			handled = False

			# ── OSM: one demand per stop location, employees round-robin ──
			osm_locations = [loc for loc in osm_by_site.get(operations_site, []) if get_coords("Location", loc)]
			if osm_locations:
				handled = True
				num_locs = len(osm_locations)
				base_h = headcount // num_locs
				extra_h = headcount % num_locs
				emp_idx = 0
				for i, loc in enumerate(osm_locations):
					current_h = base_h + (1 if i < extra_h else 0)
					loc_emps = employee_list[emp_idx:emp_idx + current_h]
					emp_idx += current_h
					if not current_h:
						continue
					demands.append({
						"acc_name": acc_name,
						"accommodation": lookup_id,
						"operations_shift": shift_name,
						"operations_site": operations_site,
						"stop_location": loc,
						"routing": "OSM",
						"group_token": shift_name,
						"start_time": shift_doc.start_time,
						"end_time": shift_doc.end_time,
						"employees": [emp_obj(e) for e in loc_emps],
					})

			# ── OLM: aggregate across shifts by (stop_location, hour) ──
			#
			# only when OSM has not already placed this shift. A site can be
			# configured under both arrangements, and both branches used to run - so the
			# same employees were generated onto two sets of cards at two different
			# stops, and the board showed the shift's demand twice over with different
			# names and headcounts.
			#
			# One Site Many Locations is configured against this specific site, so it is
			# the more specific statement of where its staff are picked up, and it wins.
			# Agreed with the process owner.
			for parent_name in ([] if handled else olm_by_site.get(operations_site, [])):
				olm_doc = olm_doc_map.get(parent_name)
				if not olm_doc or not olm_doc.transport_stop_location:
					continue
				handled = True
				stop_location = olm_doc.transport_stop_location
				# Grouped on the shift's own window, not the hour it starts in. Grouping
				# by hour put a 06:30 shift and a 06:59 one on one card, and the card
				# then had to describe both - min(start) to max(end), a window no shift
				# actually works, on a card that could name no shift at all.
				group_key = (stop_location, str(shift_doc.start_time), str(shift_doc.end_time))
				grp = olm_groups.setdefault(group_key, {
					"shifts": [], "sites": set(), "employees": [],
					"start": shift_doc.start_time, "end": shift_doc.end_time,
				})
				grp["shifts"].append(shift_name)
				grp["sites"].add(operations_site)
				grp["employees"].extend(employee_list)

			# ── Direct fallback ──
			if not handled:
				site_loc = site_location_map.get(operations_site)
				if not site_loc:
					skip(employee_list, _("No shift location: shift {0} has no site").format(shift_name))
				elif not get_coords("Location", site_loc):
					skip(employee_list, _("No shift location: site {0} has no map coordinates").format(operations_site))
				else:
					demands.append({
						"acc_name": acc_name,
						"accommodation": lookup_id,
						"operations_shift": shift_name,
						"operations_site": operations_site,
						"stop_location": site_loc,
						"routing": "Direct",
						"group_token": shift_name,
						"start_time": shift_doc.start_time,
						"end_time": shift_doc.end_time,
						"employees": [emp_obj(e) for e in employee_list],
					})

		# ── Emit aggregated OLM demands for this accommodation ──
		for (stop_location, start_key, end_key), grp in olm_groups.items():
			if not get_coords("Location", stop_location):
				skip(grp["employees"], _("No stop location: stop {0} has no coordinates").format(stop_location))
				continue
			# Several shifts can share one window - different roles finishing together -
			# so the card names the one it serves when there is one, and lists them all
			# either way. What it must never do is claim to be ad-hoc: every one of these
			# comes from an Operations Shift.
			named = sorted(set(grp["shifts"]))
			sites = sorted(s for s in grp["sites"] if s)
			demands.append({
				"acc_name": acc_name,
				"accommodation": lookup_id,
				"operations_shift": named[0] if len(named) == 1 else None,
				"operations_site": sites[0] if len(sites) == 1 else None,
				"aggregated_shifts": ", ".join(named),
				"stop_location": stop_location,
				"routing": "OLM",
				"group_token": f"GROUP-{start_key}-{end_key}",
				"start_time": grp["start"],
				"end_time": grp["end"],
				"employees": [emp_obj(e) for e in grp["employees"]],
			})

	return demands


def _without_drivers(nested_map: dict) -> dict:
	"""The demand map with every driver removed from every shift roster.

	A shift left with no riders is dropped, and so is an accommodation left with no
	shifts - an empty roster produces no shipment anyway, and carrying it through only
	means the prune pass has to clean up after it.
	"""
	rostered = set()
	for acc_data in nested_map.values():
		for emp_list in acc_data["shifts"].values():
			rostered.update(emp_list)

	drivers = driver_employees(rostered)
	if not drivers:
		return nested_map

	trimmed = {}
	for acc_name, acc_data in nested_map.items():
		shifts = {}
		for shift_name, emp_list in acc_data["shifts"].items():
			riders = [e for e in emp_list if e not in drivers]
			if riders:
				shifts[shift_name] = riders
		if shifts:
			trimmed[acc_name] = dict(acc_data, shifts=shifts)

	return trimmed


def _generation_key(demand: dict, direction: str) -> tuple:
	"""Return (generation_key, pair_group) for a demand+direction."""
	pair = f"{GEN_PREFIX}|{demand['accommodation']}|{demand['group_token']}|{demand['stop_location']}|{demand['routing']}"
	return f"{pair}|{direction}", pair


def _write_shipment(doc, demand: dict, direction: str, roster: list, gen_key: str,
					pair_group: str, relievers: dict = None) -> None:
	"""Set header + child roster on a new or existing shipment document."""
	doc.accommodation = demand["accommodation"]
	doc.operations_shift = demand["operations_shift"]
	doc.operations_site = demand["operations_site"]
	doc.stop_location = demand["stop_location"]
	doc.routing_type_badge = demand["routing"]
	doc.trip_direction = direction
	doc.start_time = demand["start_time"]
	doc.end_time = demand["end_time"]
	doc.headcount = len(roster)
	doc.source_doctype = "Operations Shift"
	doc.aggregated_shifts = demand.get("aggregated_shifts") or demand["operations_shift"] or ""
	doc.source_docname = demand["operations_shift"]  # blank when a card serves several
	doc.is_adhoc_journey = 0
	doc.generation_key = gen_key
	doc.pair_group = pair_group

	_write_roster(doc, demand, roster, relievers)


def _write_roster(doc, demand: dict, roster: list, relievers: dict = None) -> None:
	"""Replace the card's crew. Shared so a roster-only refresh writes the same rows.

	Rows with an assignment_scope were added by hand and stay, after the demand crew.
	"""
	relievers = relievers or {}
	pinned = _pinned_rows(doc)
	held = {row.employee_id for row in pinned}
	doc.set("transportation_shipment_employee", [])
	for emp in roster:
		if emp["id"] in held:
			continue
		row = {
			"employee_id": emp["id"],
			"employee_name": emp["name"],
			"cell_number": emp["mobile"],
			"accommodation": demand["accommodation"],
			"stop_location": demand["stop_location"],
			"operation_site": demand["operations_site"] or emp.get("site"),
		}
		# Who this rider is standing in for, so the drawer can badge them and say who is
		# away and for how long. Stamped rather than looked up at render
		# time: the manifest is printed and carried, and it has to still make sense
		# tomorrow when the schedule row behind it has moved on.
		cover = relievers.get(emp["id"])
		if cover:
			row.update({
				"is_reliever": 1,
				"relieving_employee": cover.get("relieving_employee"),
				"relieving_employee_name": _covered_name(cover),
				"absence_reason": cover.get("absence_reason"),
				"leave_from": cover.get("leave_from"),
				"leave_to": cover.get("leave_to"),
			})
		doc.append("transportation_shipment_employee", row)
	for row in pinned:
		row.idx = 0  # renumbered by append
		doc.append("transportation_shipment_employee", row)
	doc.headcount = len(doc.transportation_shipment_employee)


def _covered_name(cover: dict) -> str:
	"""The covered person's name, or "Not available" when their record is incomplete.

	A reliever whose covered person cannot be resolved is still shown and marked; the
	name reads as unavailable rather than blank or hidden.
	"""
	return (cover or {}).get("relieving_employee_name") or frappe._("Not available")


def _date_or_none(value):
	return str(value) if value else None


def _row_signature(row) -> tuple:
	"""What the driver sees for one stored rider: who, and the cover details if any."""
	return (
		row.employee_id,
		row.employee_name,
		row.relieving_employee or None,
		row.relieving_employee_name or None,
		row.absence_reason or None,
		_date_or_none(row.leave_from),
		_date_or_none(row.leave_to),
	)


def _roster_signature(emp: dict, cover: dict = None) -> tuple:
	"""The same tuple for a rider the generator is about to write."""
	if not cover:
		return (emp["id"], emp["name"], None, None, None, None, None)
	return (
		emp["id"],
		emp["name"],
		cover.get("relieving_employee") or None,
		_covered_name(cover),
		cover.get("absence_reason") or None,
		_date_or_none(cover.get("leave_from")),
		_date_or_none(cover.get("leave_to")),
	)


def _pinned_rows(doc) -> list:
	return [row for row in doc.get("transportation_shipment_employee") or [] if row.get("assignment_scope")]


# ─── What a run changed, per card ─────────────────────────────────────────────
#
# Riders are compared by employee_id. _write_roster re-creates every child row, so
# Frappe's Version diff (which matches rows by name) reports every rider as replaced.

RIDER = "Rider"
COVERING = "Covering"
HEADER_FIELDS = ("start_time", "end_time", "operations_site", "stop_location", "routing_type_badge",
				 "aggregated_shifts")
HEADER_LABELS = {
	"start_time": "Start Time",
	"end_time": "End Time",
	"operations_site": "Operations Site",
	"stop_location": "Stop Location",
	"routing_type_badge": "Routing Type",
	"aggregated_shifts": "Shifts",
}


def _crew(doc) -> dict:
	"""{employee_id: row signature} for the card's stored riders."""
	return {row.employee_id: _row_signature(row) for row in doc.get("transportation_shipment_employee") or []}


def _cover_label(sig) -> str:
	"""Who a rider covers, as one line: name, reason and leave dates when known."""
	if not sig[2]:
		return ""
	details = ", ".join(str(v) for v in (sig[4], sig[5] and sig[6] and f"{sig[5]} - {sig[6]}") if v)
	return f"{sig[3] or sig[2]} ({details})" if details else (sig[3] or sig[2])


def _change(emp, name, field, old, new) -> dict:
	return {"employee": emp, "employee_name": name, "shift": None, "field": field,
			"old": old or "", "new": new or "", "reason": None}


def _crew_diff(before: dict, after: dict) -> list:
	"""Riders added, removed, and riders whose cover changed, matched by employee id.

	Both sides are ``{employee_id: signature}`` (see _row_signature); order is ignored.
	"""
	changes = []
	for emp, sig in after.items():
		if emp not in before:
			changes.append(_change(emp, sig[1], RIDER, "", sig[1]))
		elif before[emp][2:] != sig[2:]:
			changes.append(_change(emp, sig[1], COVERING, _cover_label(before[emp]), _cover_label(sig)))
	for emp, sig in before.items():
		if emp not in after:
			changes.append(_change(emp, sig[1], RIDER, sig[1], ""))
	return changes


def _header_value(field, value):
	if not value:
		return None
	if field in ("start_time", "end_time"):
		# The database gives timedelta, the demand whatever Operations Shift returned.
		return str(get_time(value))
	return str(value)


def _header(doc) -> dict:
	return {field: _header_value(field, doc.get(field)) for field in HEADER_FIELDS}


def _header_diff(before: dict, doc) -> list:
	"""Header fields that differ between ``before`` (raw values) and ``doc``."""
	changes = []
	for field in HEADER_FIELDS:
		old, new = _header_value(field, before.get(field)), _header_value(field, doc.get(field))
		if old != new:
			changes.append(_change(None, None, _(HEADER_LABELS[field]), old, new))
	return changes


def _record(summary: dict, card, action: str, changes=(), direction=None, note=None) -> None:
	"""Add one card's result to summary["cards"]; a card already listed is merged.

	``card`` is a shipment doc, a live-card row, or a dict with name/status/accommodation/shift.
	"""
	cards = summary.setdefault("cards", [])
	name = card.get("name")
	# ponytail: linear scan, about a thousand live cards a run
	entry = next((e for e in cards if e["card"] == name), None)
	if entry:
		entry["changes"].extend(changes)
		if action != "unchanged" and (entry["action"] == "unchanged" or action == "cancelled"):
			entry["action"] = action
		entry["note"] = note or entry.get("note")
		return
	cards.append({
		"card": name,
		"action": action,
		"direction": direction or (_own_direction(card) if card.get("trip_direction") else card.get("direction")),
		"status": card.get("status"),
		"accommodation": card.get("accommodation"),
		"shift": card.get("operations_shift") or card.get("aggregated_shifts") or card.get("shift"),
		"note": note,
		"changes": list(changes),
	})


def _card_shifts(card) -> set:
	if not card:
		return set()
	shifts = {card.get("operations_shift")} | set((card.get("aggregated_shifts") or "").split(", "))
	return shifts - {None, ""}


def _rider_reason(change: dict, old_card, new_card, emp_shift: dict, skip_reason: str | None) -> str:
	"""Why a rider joined or left a card, in the coordinator's terms.

	``old_card`` carried the rider before the run, ``new_card`` carries them now; either is
	None when there is no such card. Cards are dicts with accommodation, operations_shift,
	aggregated_shifts and is_split_overflow.
	"""
	if change["field"] == COVERING:
		return _("Reliever changed")
	if change["field"] != RIDER:
		return _("Shift times, stop or route changed")

	added = bool(change["new"])
	if not (old_card if added else new_card):
		if added:
			return _("Employee added to roster")
		if skip_reason and skip_reason.startswith((_("Day off applied"), _("On approved leave"))):
			return skip_reason
		if skip_reason:
			return _("Employee removed from roster: {0}").format(skip_reason)
		return _("Employee removed from roster")

	old_card, new_card = old_card or {}, new_card or {}
	if old_card.get("accommodation") != new_card.get("accommodation"):
		return _("Accommodation changed")
	shift = emp_shift.get(change["employee"])
	if shift and shift not in _card_shifts(old_card):
		return _("Shift changed")
	if new_card.get("is_split_overflow"):
		return _("Moved to overflow card (bus full)")
	return _("Shift times, stop or route changed")


def _refresh_assigned_roster(name: str, demand: dict, roster: list, relievers: dict = None,
							 changes: list | None = None) -> bool:
	"""Bring a PLACED card's crew up to date without disturbing where it is placed.

	A shipment answers two different questions: WHERE the bus goes, which the Route
	Plan owns once the card is on a lane, and WHO rides it, which the roster owns
	every day. The generator used to skip an Assigned card entirely - "Assigned ->
	leave untouched" - so a crew change after the card was placed never reached the
	driver's manifest, and the only way to pick it up was to unassign the card and
	re-plan the run.

	Only the roster and headcount move. The identity fields are deliberately left
	alone: generation_key and pair_group are what the Route Plan Assignment row
	points at, and rewriting them would orphan the placement this is trying to
	preserve. Returns True when something actually changed, so an unchanged card is
	not saved and does not churn `modified`. ``changes``, when given, receives the crew diff.
	"""
	relievers = relievers or {}
	doc = frappe.get_doc("Transportation Shipment", name)
	# The reliever tag is part of the crew, not decoration: the same people with a
	# different person being covered is still a change the driver needs to see.
	before = [_row_signature(row) for row in doc.transportation_shipment_employee]
	pinned = _pinned_rows(doc)
	held = {row.employee_id for row in pinned}
	after = [
		_roster_signature(emp, relievers.get(emp["id"]))
		for emp in roster
		if emp["id"] not in held
	] + [_row_signature(row) for row in pinned]
	if before == after:
		return False

	if changes is not None:
		changes.extend(_crew_diff({sig[0]: sig for sig in before}, {sig[0]: sig for sig in after}))
	_write_roster(doc, demand, roster, relievers)
	doc.save(ignore_permissions=True)
	return True


@frappe.whitelist()
def generate_transportation_shipments() -> dict:
	"""Idempotently materialize/refresh Transportation Shipment records.

	Entry point for both the daily scheduler and the canvas "Generate" button.
	Returns a summary dict of what changed, plus ``skipped`` and ``failed`` rows
	(``employee``, ``employee_name``, ``reason``) for eligible employees left without a card.
	"""
	# The scheduler runs as Administrator; guard interactive/API calls. The button
	# lives on the Transportation Schedule canvas, which is the transport team's own
	# board, so the roles that run it may refresh their own cards instead
	# of having to ask a System Manager.
	scheduled = frappe.session.user == "Administrator"
	if not scheduled:
		frappe.only_for(GENERATE_ROLES)

	skipped = {}  # employee -> why no demand was built for them
	skipped_sites = {}  # Transport Required = No site -> its riders
	failed = {}  # employee -> row, for riders of a demand that raised
	# Rolled back to here, not to the start of the transaction: the nightly run is a Processa
	# script, and a full rollback would also take the engine's uncommitted instance with it.
	frappe.db.savepoint(GENERATION_SAVEPOINT)
	try:
		# First: a night with no demand must still expire them.
		expired = _expire_single_day_rows(getdate(today()))

		nested_map = get_grouped_employees_by_accommodation(skipped=skipped, skipped_sites=skipped_sites)
		demands = build_demand_descriptors(nested_map, skipped=skipped)

		# Resolved once for the whole run rather than per card: the overlay is a handful of
		# rows and every demand asks the same question of it.
		relievers = reliever_context()

		summary = {"created": 0, "updated": 0, "refreshed": 0, "deleted": 0, "errors": 0,
		           "repaired": 0, "overflowed": 0, "flagged": 0, "pruned": False, "expired": expired,
		           "skipped_sites": {site: len(emps) for site, emps in skipped_sites.items()},
		           "cards": []}

		# A rider pinned to a card by hand rides that card only, so they leave the demand
		# roster of that direction and no demand card seats them as well.
		pinned = _pins()

		# What today's roster asks for, one entry per card: the same riders both ways, each
		# leg on its own card. Collecting a different shift's crew on the same run is a
		# Mixed trip the dispatcher builds on the canvas, not something a card's roster says.
		targets = {}

		def target(demand, direction, crew_relievers):
			roster = [emp for emp in demand["employees"] if (emp["id"], direction) not in pinned]
			gen_key, pair_group = _generation_key(demand, direction)
			targets[gen_key] = (demand, direction, roster, pair_group, crew_relievers)
			return roster

		for demand in demands:
			if not demand["employees"]:
				continue
			target(demand, "Outward", relievers)
			if not _overnight(demand):
				target(demand, "Return", relievers)

		# A run that computed NO demand has no authority over any card. The demand builder
		# returns {} for ordinary reasons (no Active Operations Shift, nobody allocated, or no
		# Accommodation Checkin Checkout carrying an employee), indistinguishable from "nobody
		# needs a bus today". Pruning on that deleted the whole pool once (551 cards), and
		# taking riders off placed cards on it would empty every bus. Last night's crew
		# going home does not count as demand for this check.
		if targets:
			# A shift that crosses midnight ends this morning, so its bus home carries the
			# crew rostered on it yesterday, not the one starting tonight.
			yesterday = add_days(today(), -1)
			night_relievers = reliever_context(yesterday)
			night_map = get_grouped_employees_by_accommodation(on_date=yesterday)
			for demand in build_demand_descriptors(night_map):
				if demand["employees"] and _overnight(demand):
					for emp in target(demand, "Return", night_relievers):
						skipped.pop(emp["id"], None)
			emp_shift = _employee_shifts(night_map)
			emp_shift.update(_employee_shifts(nested_map))
			_reconcile(targets, set(targets), summary, failed, emp_shift=emp_shift, skipped=skipped)
		current_keys = set(targets)

		_report(summary, skipped, failed, scheduled)
		if current_keys or expired:
			frappe.db.commit()
	except Exception:
		# Partial writes go; the failure itself must survive the rollback.
		frappe.db.rollback(save_point=GENERATION_SAVEPOINT)
		title = _("Transportation Shipment Generation Failed")
		trace = frappe.get_traceback()
		frappe.log_error(title=title, message=trace)
		if scheduled:
			_alert(title, f"<pre>{escape_html(trace)}</pre>")
		frappe.db.commit()
		raise

	frappe.logger().info(f"generate_transportation_shipments: {summary}")
	return summary


def _employee_shifts(nested_map: dict) -> dict:
	"""{employee: rostered shift} from a demand map."""
	return {
		emp: shift
		for acc_data in (nested_map or {}).values() if isinstance(acc_data, dict)
		for shift, emps in (acc_data.get("shifts") or {}).items()
		for emp in emps
	}


@frappe.whitelist(methods=["POST"])
def enqueue_transportation_shipments() -> dict:
	"""Start a background generation run, or join the one already running. Returns its run_id."""
	frappe.only_for(GENERATE_ROLES)
	from frappe.utils.background_jobs import is_job_enqueued

	if is_job_enqueued(GENERATION_JOB_ID):
		return {"run_id": frappe.cache.get_value(GENERATION_RUN_KEY), "status": "running"}

	run_id = frappe.generate_hash(length=10)
	frappe.cache.set_value(GENERATION_RUN_KEY, run_id, expires_in_sec=GENERATION_TIMEOUT)
	frappe.enqueue(
		"one_fm.one_fm.doctype.transportation_shipment.shipment_generator.run_generation_job",
		queue="long",
		timeout=GENERATION_TIMEOUT,
		job_id=GENERATION_JOB_ID,
		deduplicate=True,
		run_id=run_id,
	)
	return {"run_id": run_id, "status": "queued"}


def run_generation_job(run_id: str) -> None:
	"""Background body of the canvas button. Runs as the user who pressed it."""
	try:
		result = {"run_id": run_id, "status": "done", "summary": generate_transportation_shipments()}
	except Exception as e:
		# generate_transportation_shipments has already logged the traceback.
		result = {"run_id": run_id, "status": "failed", "error": str(e) or type(e).__name__}
	frappe.cache.set_value(GENERATION_RESULT_KEY, result, expires_in_sec=3600)


@frappe.whitelist()
def get_generation_status(run_id: str) -> dict:
	"""running while the job is queued or started; done or failed once it wrote its result; lost otherwise."""
	frappe.only_for(GENERATE_ROLES)
	from frappe.utils.background_jobs import is_job_enqueued

	result = frappe.cache.get_value(GENERATION_RESULT_KEY)
	if result and result.get("run_id") == run_id:
		return result
	if is_job_enqueued(GENERATION_JOB_ID) and frappe.cache.get_value(GENERATION_RUN_KEY) == run_id:
		return {"run_id": run_id, "status": "running"}
	# The worker died or hit the timeout before writing a result.
	return {"run_id": run_id, "status": "lost"}


def _overnight(demand: dict) -> bool:
	"""A shift whose end time is at or before its start time ends the next morning."""
	start, end = demand.get("start_time"), demand.get("end_time")
	return start is not None and end is not None and end <= start


def _reconcile(targets: dict, current_keys: set, summary: dict, failed: dict,
			   emp_shift: dict | None = None, skipped: dict | None = None) -> None:
	"""Put today's demand on cards, settle orphaned placed cards and prune the pool.

	Every card the run touches is recorded in summary["cards"], each rider change with a reason.
	"""
	cards = _live_cards()
	# Where each rider was before anything is written.
	before = {(emp, _own_direction(card)): card.name for card in cards.values() for emp in card.riders}
	summary["repaired"] = _repair_mixed_keys(cards, current_keys)
	families = _families(cards, current_keys)
	seats = _SeatCheck()

	owner = {}  # (employee, direction) -> the card that carries them today
	# Every card that carries a rider. Not owner's values: a rider can ride home twice
	# in one day (last night's shift and today's), so one card would overwrite the other.
	carrying = set()
	for gen_key, (demand, direction, roster, pair_group, relievers) in targets.items():
		try:
			family = families.get(gen_key)
			if not family:
				if not roster:
					continue
				doc = frappe.new_doc("Transportation Shipment")
				doc.status = "Unassigned"
				_write_shipment(doc, demand, direction, roster, gen_key, pair_group, relievers)
				doc.insert(ignore_permissions=True)
				summary["created"] += 1
				_record(summary, doc, "created", _crew_diff({}, _crew(doc)))
				owner.update({(emp["id"], direction): doc.name for emp in roster})
				carrying.add(doc.name)
				continue

			carried = _distribute(
				family, demand, direction, roster, gen_key, pair_group, relievers, seats, summary
			)
			owner.update({(emp, direction): card for emp, card in carried.items()})
			carrying.update(carried.values())
		except Exception as e:
			summary["errors"] += 1
			frappe.log_error(frappe.get_traceback(), "Transportation Shipment Generation Error")
			reason = str(e) or type(e).__name__
			for emp in roster:
				failed[emp["id"]] = {"employee": emp["id"], "employee_name": emp["name"], "reason": reason}

	produced = {card.name for family in families.values() for card in family}
	summary["flagged"] = _settle_orphans(cards, produced, owner, summary)

	summary["pruned"] = True
	# carrying includes overflow cards made this run: their `#n` keys are never produced.
	removed = []
	summary["deleted"] = _prune_stale(current_keys, keep=produced | carrying, removed=removed)
	for card in removed:
		_record(summary, card, "cancelled")

	_explain(summary, cards, before, owner, emp_shift or {}, skipped or {})


def _explain(summary: dict, cards: dict, before: dict, owner: dict, emp_shift: dict, skipped: dict) -> None:
	"""Fill each recorded card's camp and shift, and each change's shift and reason."""
	fields = ["name", "status", "accommodation", "operations_shift", "aggregated_shifts", "is_split_overflow"]
	touched = [e["card"] for e in summary.get("cards", []) if e["action"] != "cancelled"]
	now = {
		row.name: row
		for row in (frappe.get_all("Transportation Shipment", filters={"name": ["in", touched]}, fields=fields)
					if touched else [])
	}

	for entry in summary.get("cards", []):
		card = now.get(entry["card"]) or cards.get(entry["card"]) or {}
		entry["accommodation"] = entry["accommodation"] or card.get("accommodation")
		entry["shift"] = entry["shift"] or card.get("operations_shift") or card.get("aggregated_shifts")
		entry["status"] = card.get("status") or entry["status"]
		for change in entry["changes"]:
			emp = change["employee"]
			change["shift"] = emp_shift.get(emp) or entry["shift"]
			if change["field"] == RIDER and change["new"]:
				old = before.get((emp, entry["direction"]))
				old_card = cards.get(old) if old and old != entry["card"] else None
				new_card = card
			else:
				old_card = cards.get(entry["card"]) or card
				new = owner.get((emp, entry["direction"]))
				new_card = (now.get(new) or cards.get(new) or {}) if new and new != entry["card"] else None
			change["reason"] = _rider_reason(change, old_card, new_card, emp_shift, skipped.get(emp))


# ─── What the run left undone ─────────────────────────────────────────────────

SKIP_REASONS_CACHE_KEY = "transportation_shipment_skip_reasons"


def _report(summary: dict, skipped: dict, failed: dict, scheduled: bool) -> None:
	"""Add generated/skipped/failed to the summary; a scheduled run alerts on any of them."""
	summary["generated"] = summary["created"] + summary["overflowed"]
	summary["failed"] = list(failed.values())
	summary["skipped"] = _unplaced(skipped, failed)
	actions = [entry["action"] for entry in summary.setdefault("cards", [])]
	summary["counts"] = {action: actions.count(action) for action in ("created", "updated", "unchanged", "cancelled")}
	summary["counts"].update(skipped=len(summary["skipped"]), failed=len(summary["failed"]))

	# The Traceability Matrix shows the same reason against each Missing row.
	frappe.cache.set_value(
		SKIP_REASONS_CACHE_KEY,
		{row["employee"]: row["reason"] for row in summary["skipped"] + summary["failed"]},
		expires_in_sec=2 * 24 * 60 * 60,
	)

	if scheduled and summary.get("skipped_sites"):
		# Expected behaviour, so logged for the coordinators but never emailed.
		frappe.log_error(
			title=_("Transportation Shipment Generation: {0} sites skipped (Transport Required = No)").format(
				len(summary["skipped_sites"])
			),
			message=_skipped_sites_table(summary["skipped_sites"]),
		)

	if not scheduled or not (summary["skipped"] or summary["failed"]):
		return
	title = _("Transportation Shipment Generation: {0} skipped, {1} failed").format(
		len(summary["skipped"]), len(summary["failed"])
	)
	table = _report_table(summary["skipped"], summary["failed"])
	frappe.log_error(title=title, message=table)
	_alert(title, table)


def _unplaced(skipped: dict, failed: dict) -> list:
	"""Eligible employees with no card (the matrix's Missing rows), each with a reason."""
	from one_fm.one_fm.page.transportation_schedule.traceability_matrix import STATUS_MISSING, _build_rows

	try:
		rows = _build_rows(getdate(today()))
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Transportation Shipment Skip Report Error")
		return []
	return [
		{
			"employee": row["id"],
			"employee_name": row["name"],
			"reason": skipped.get(row["id"]) or _("Demand produced but no card; see Error Log"),
		}
		for row in rows
		if row["status"] == STATUS_MISSING and row["id"] not in failed
	]


def _report_table(skipped: list, failed: list) -> str:
	head = "".join(f"<th>{label}</th>" for label in (_("Result"), _("Employee"), _("Name"), _("Reason")))
	body = "".join(
		"<tr>" + "".join(
			f"<td>{escape_html(value or '')}</td>"
			for value in (result, row["employee"], row["employee_name"], row["reason"])
		) + "</tr>"
		for result, rows in ((_("Skipped"), skipped), (_("Failed"), failed))
		for row in rows
	)
	return f'<table class="table table-sm"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _skipped_sites_table(skipped_sites: dict) -> str:
	head = f"<th>{_('Operations Site')}</th><th>{_('Riders')}</th>"
	body = "".join(
		f"<tr><td>{escape_html(site)}</td><td>{count}</td></tr>" for site, count in sorted(skipped_sites.items())
	)
	return f'<table class="table table-sm"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _alert(subject: str, message: str) -> None:
	"""Email the Shipment Alert Recipient. A failed alert never fails the run."""
	try:
		recipient = frappe.db.get_single_value("Transportation Settings", "shipment_alert_user")
		if recipient:
			frappe.sendmail(recipients=[recipient], subject=subject, message=message)
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Transportation Shipment Alert Error")


# ─── One rider, one live card per direction ───────────────────────────────────
#
# A card is found again each night by its generation_key, which is built from the camp,
# the shift (or an OLM shift window), the stop, the arrangement and the direction. When
# any of those changes for a placed card, today's roster produces a different key: the
# generator builds a new card for it while the placed one keeps the crew it had, and the
# same people ride two buses. A split did the same from the other side - the overflow's
# `#n` key is never produced, so the nightly refresh put every rider back on the parent.
#
# So the run reconciles by rider, not by key: a card whose key is produced shares that
# demand with its split overflow cards, and a placed card whose key is not produced gives
# up every rider who is now carried somewhere else, and is flagged for the dispatcher.

LIVE_STATUSES = ("Unassigned", "Assigned")
MIXED = "Mixed"


def _live_cards() -> dict:
	"""{name: card} for every live shift-generated card, with its riders, oldest first."""
	cards = {}
	for row in frappe.get_all(
		"Transportation Shipment",
		filters={"source_doctype": "Operations Shift", "status": ["in", LIVE_STATUSES]},
		fields=["name", "status", "generation_key", "trip_direction", "pre_merge_trip_direction",
				"is_split_overflow", "split_root", "needs_replan", "creation",
				"accommodation", "operations_shift", "aggregated_shifts"],
		order_by="creation asc",
	):
		row.riders = []
		row.pins = []
		cards[row.name] = row
	if not cards:
		return cards

	for rider in frappe.get_all(
		"Transportation Shipment Employee",
		filters={"parenttype": "Transportation Shipment", "parent": ["in", list(cards)]},
		fields=["parent", "employee_id"] + (["assignment_scope"] if _tracks_scope() else []),
		order_by="idx asc",
	):
		cards[rider.parent].riders.append(rider.employee_id)
		if rider.get("assignment_scope"):
			cards[rider.parent].pins.append(rider.employee_id)
	return cards


# ─── Riders added by hand ─────────────────────────────────────────────────────
#
# A row with an assignment_scope was put on its card from the Traceability Matrix.
# "Permanent" stays on that card on every run; "Today Only" stays until the first run
# after its assigned_on date. Blank rows belong to the generator, as before.

PINNED_SCOPES = ("Permanent", "Today Only")


def _tracks_scope() -> bool:
	# The columns arrive with a migrate; until then no row can be pinned.
	return frappe.db.has_column("Transportation Shipment Employee", "assignment_scope")


def _pins() -> dict:
	"""{(employee, direction): card} for every pinned rider on a live card of any source."""
	if not _tracks_scope():
		return {}
	rows = frappe.get_all(
		"Transportation Shipment Employee",
		filters={"parenttype": "Transportation Shipment", "assignment_scope": ["in", PINNED_SCOPES]},
		fields=["parent", "employee_id"],
	)
	if not rows:
		return {}
	cards = {
		c.name: c
		for c in frappe.get_all(
			"Transportation Shipment",
			filters={"name": ["in", list({r.parent for r in rows})], "status": ["in", LIVE_STATUSES]},
			fields=["name", "trip_direction", "pre_merge_trip_direction"],
		)
	}
	return {
		(r.employee_id, _own_direction(cards[r.parent])): r.parent
		for r in rows
		if r.parent in cards and r.employee_id
	}


def _lapsed(employee_ids) -> set:
	"""Employees who are no longer Active or have no open accommodation check-in."""
	from one_fm.one_fm.page.transportation_schedule.traceability_matrix import _latest_checkins

	if not employee_ids:
		return set()
	active = set(frappe.get_all(
		"Employee", filters={"name": ["in", list(employee_ids)], "status": "Active"}, pluck="name"
	))
	checkins = _latest_checkins(list(active)) if active else {}
	return {
		emp for emp in employee_ids
		if emp not in active or not checkins.get(emp) or checkins[emp].checked_out
	}


def _expire_single_day_rows(on_date) -> int:
	"""Take expired hand-added riders off every live card. Returns the rows removed.

	Expired: a "Today Only" row dated before ``on_date``, and a "Permanent" row whose
	employee is no longer Active or has no open check-in. The card is saved so the new
	headcount reaches its plan rows. A manual pool card left empty is deleted; a placed
	card left empty is flagged for the dispatcher.
	"""
	if not _tracks_scope():
		return 0
	rows = frappe.get_all(
		"Transportation Shipment Employee",
		filters={"parenttype": "Transportation Shipment", "assignment_scope": ["in", PINNED_SCOPES]},
		fields=["name", "parent", "employee_id", "assignment_scope", "assigned_on"],
	)
	lapsed = _lapsed({r.employee_id for r in rows if r.assignment_scope == "Permanent" and r.employee_id})
	drop = {}
	for r in rows:
		if r.assignment_scope == "Today Only":
			expired = not r.assigned_on or getdate(r.assigned_on) < on_date
		else:
			expired = r.employee_id in lapsed
		if expired:
			drop.setdefault(r.parent, set()).add(r.name)
	if not drop:
		return 0

	live = frappe.get_all(
		"Transportation Shipment",
		filters={"name": ["in", list(drop)], "status": ["in", LIVE_STATUSES]},
		pluck="name",
	)
	removed = 0
	for name in live:
		try:
			doc = frappe.get_doc("Transportation Shipment", name)
			doc.set("transportation_shipment_employee", [
				row for row in doc.transportation_shipment_employee if row.name not in drop[name]
			])
			for idx, row in enumerate(doc.transportation_shipment_employee, start=1):
				row.idx = idx
			removed += len(drop[name])
			if not doc.transportation_shipment_employee and doc.status == "Unassigned" and not doc.source_doctype:
				_release_manifest_references(name)
				_delete_card(name)
				continue
			doc.save(ignore_permissions=True)
			if not doc.transportation_shipment_employee and doc.status == "Assigned":
				_set_replan_flag(doc, _("No riders are left on this card."))
		except Exception:
			frappe.log_error(frappe.get_traceback(), "Transportation Shipment Pin Expiry Error")
	return removed


def _own_direction(card):
	"""The way a card's riders travel, which a merge into a Mixed trip stops showing."""
	if card.trip_direction == MIXED:
		return card.pre_merge_trip_direction or None
	return card.trip_direction


def _repair_mixed_keys(cards: dict, current_keys: set) -> int:
	"""Give back the key a merge-era re-key took off a card.

	rekey_olm_shipments_on_shift_window built each key from the card's trip_direction,
	which a merge had already overwritten with "Mixed" - so a merged Outward card was
	keyed `...|Mixed`, a key no run produces, and the next run built it a twin. The card's
	real direction is the one the merge recorded. Only the direction segment changes, and
	only when that key is produced today and no other live card holds it: with a twin
	already holding it, two cards under one key would make the lookup arbitrary and the
	prune delete the other, so the card is left to _settle_orphans instead.

	Placements are unaffected: plan rows and the canvas find a card by its name.
	"""
	held = {card.generation_key for card in cards.values()}
	repaired = 0
	for card in cards.values():
		key = card.generation_key or ""
		if card.is_split_overflow or not key.endswith(f"|{MIXED}") or not card.pre_merge_trip_direction:
			continue

		candidate = f"{key[:-len(MIXED)]}{card.pre_merge_trip_direction}"
		if candidate not in current_keys or candidate in held:
			continue

		frappe.db.set_value(
			"Transportation Shipment", card.name, "generation_key", candidate, update_modified=False
		)
		card.generation_key = candidate
		held.add(candidate)
		repaired += 1
	return repaired


def _families(cards: dict, current_keys: set) -> dict:
	"""{produced key: [root card, *its split overflow cards]}.

	An overflow card's own key is `<root key>#n` and is never produced, so membership is
	read off split_root, not the key. With two live cards under one key the oldest is the
	root and the other is left to _settle_orphans.
	"""
	families = {}
	root_key = {}
	for card in cards.values():
		if not card.is_split_overflow and card.generation_key in current_keys \
				and card.generation_key not in families:
			families[card.generation_key] = [card]
			root_key[card.name] = card.generation_key

	for card in cards.values():
		if card.is_split_overflow and card.split_root in root_key:
			families[root_key[card.split_root]].append(card)
	return families


def _distribute(family, demand, direction, roster, gen_key, pair_group, relievers, seats,
				summary) -> dict:
	"""Share one demand's riders across a root card and its overflow cards.

	Returns {employee: card} for every rider placed.

	- A rider already on a member stays there. With one rider on several members, the
	  newest member keeps them: that is the card a split moved them to.
	- A rider who is no longer in the demand leaves whichever member had them.
	- A joiner never pushes a placed card past the seats its bus has left. Placed members
	  take what fits, then an unplaced member takes the rest, then a new overflow card in
	  the pool does.

	Leavers are written before any joiner is seated: the seat check reads every card's
	headcount from the database, and a parent that had re-absorbed its overflow riders
	would otherwise still count them.
	"""
	by_id = {emp["id"]: emp for emp in roster}
	order = [emp["id"] for emp in roster]

	holder = {}
	for card in sorted(family, key=lambda c: c.creation, reverse=True):
		for emp in card.riders:
			if emp in by_id:
				holder.setdefault(emp, card.name)

	root = family[0]
	changed = set()
	changes = {card.name: [] for card in family}

	def write(card):
		crew = [by_id[emp] for emp in order if holder.get(emp) == card.name]
		if card is root and card.status == "Unassigned":
			# Unplaced, so its header follows the demand too (times, sites, shifts).
			doc = frappe.get_doc("Transportation Shipment", card.name)
			header, riders = _header(doc), _crew(doc)
			_write_shipment(doc, demand, direction, crew, gen_key, pair_group, relievers)
			after = _crew(doc)
			diff = _header_diff(header, doc) + _crew_diff(riders, after)
			# Nothing a rider or driver sees moved: no save, no `modified` churn, no Version.
			if diff or riders != after:
				doc.save(ignore_permissions=True)
			if diff:
				changed.add(card.name)
				changes[card.name].extend(diff)
		elif _refresh_assigned_roster(card.name, demand, crew, relievers, changes=changes[card.name]):
			changed.add(card.name)

	for card in family:
		write(card)

	waiting = [emp for emp in order if emp not in holder]
	gained = []
	for card in family:
		if not waiting:
			break
		if card.status == "Assigned":
			staying = sum(1 for held_by in holder.values() if held_by == card.name) + len(card.pins or ())
			take = seats.room(card.name, staying, len(waiting))
		else:
			take = len(waiting)
		if take:
			for emp in waiting[:take]:
				holder[emp] = card.name
			waiting = waiting[take:]
			gained.append(card)

	for card in gained:
		write(card)

	for card in family:
		carries = bool(card.pins) or any(held_by == card.name for held_by in holder.values())
		if not carries and card.status == "Unassigned" and card is not root:
			# An unplaced overflow card nobody rides any more.
			_release_manifest_references(card.name)
			_delete_card(card.name)
			summary["deleted"] += 1
			changed.discard(card.name)
			_record(summary, card, "cancelled", changes[card.name])
			continue
		empty = not carries and card.status == "Assigned"
		_set_replan_flag(card, _("No riders are left on this card.") if empty else None)
		_record(summary, card, "updated" if changes[card.name] else "unchanged", changes[card.name])

	if root.status == "Unassigned":
		# Counts only a pool card that really changed.
		summary["updated"] += root.name in changed
		changed.discard(root.name)
	summary["refreshed"] += len(changed)

	if waiting:
		overflow = _new_overflow(root.name, demand, direction, [by_id[emp] for emp in waiting], relievers)
		holder.update({emp: overflow for emp in waiting})
		summary["overflowed"] += 1
		_record(summary, frappe._dict(name=overflow, status="Unassigned"), "created", _crew_diff({}, {
			emp: _roster_signature(by_id[emp], (relievers or {}).get(emp)) for emp in waiting
		}), direction=direction)

	return holder


def _new_overflow(root_name: str, demand: dict, direction: str, crew: list, relievers: dict) -> str:
	"""An unplaced overflow card for joiners the placed card's bus has no seats for.

	Built the way split_shipment_for_capacity builds one, so the canvas, the pairing and
	the lineage treat it like any other overflow. The direction is the riders' own: a
	merged root reads Mixed, and an unplaced card in no trip is not.
	"""
	from one_fm.one_fm.doctype.transportation_shipment.transportation_shipment import (
		SPLIT_INHERITED_FIELDS,
		_next_split_key,
	)

	root = frappe.get_doc("Transportation Shipment", root_name)
	doc = frappe.new_doc("Transportation Shipment")
	for field in SPLIT_INHERITED_FIELDS:
		doc.set(field, root.get(field))
	doc.status = "Unassigned"
	doc.trip_direction = direction
	doc.pre_merge_trip_direction = None
	doc.is_split_overflow = 1
	doc.split_parent = root.name
	doc.split_root = root.split_root or root.name
	doc.generation_key = _next_split_key(root.generation_key)
	_write_roster(doc, demand, crew, relievers)
	doc.insert(ignore_permissions=True)
	return doc.name


def _settle_orphans(cards: dict, produced: set, owner: dict, summary: dict) -> int:
	"""Take riders off placed cards today's roster no longer produces, and flag them.

	Taken off: riders now carried on another card in the same direction - proof they
	moved - and riders who are no longer Active, have no open check-in or are on approved
	leave. Any other rider with no card today is left on and named in the reason: an
	empty demand for them can be a data gap (an unmapped stop, a missing shift), and
	emptying a bus on a gap is worse than asking.

	The card is not deleted or taken off its lane. Changing a plan from here would skip
	the stop renumbering, the merge bookkeeping, the seat check and the lock windows that
	a save on the canvas runs; removing the block there does all of it, and the next run
	prunes the card once it is back in the pool. Returns how many cards are flagged.
	"""
	orphans = [card for card in cards.values() if card.name not in produced and card.status == "Assigned"]
	riders = {emp for card in orphans for emp in card.riders if emp}
	gone = (_lapsed(riders) | set(absent_employees(getdate(today()), riders))) if riders else set()

	flagged = 0
	for card in orphans:
		try:
			direction = _own_direction(card)
			moved = {emp: owner[(emp, direction)] for emp in card.riders if (emp, direction) in owner}
			left = [emp for emp in card.riders if emp in gone and emp not in moved]
			stays = [emp for emp in card.riders if emp not in moved and emp not in gone]

			changes = []
			if moved or left:
				doc = frappe.get_doc("Transportation Shipment", card.name)
				for row in [r for r in doc.transportation_shipment_employee
							if r.employee_id in moved or r.employee_id in gone]:
					changes.append(_change(row.employee_id, row.employee_name, RIDER, row.employee_name, ""))
					doc.remove(row)
				doc.headcount = len(doc.transportation_shipment_employee)
				doc.save(ignore_permissions=True)
				summary["refreshed"] += 1

			reason = _replan_reason(moved, stays, left)
			_set_replan_flag(card, reason)
			_record(summary, card, "updated" if changes else "unchanged", changes, note=reason)
			flagged += 1
		except Exception:
			summary["errors"] += 1
			frappe.log_error(frappe.get_traceback(), "Transportation Shipment Orphan Error")
	return flagged


def _replan_reason(moved: dict, stays: list, left: list = ()) -> str:
	parts = [_(
		"Today's roster no longer matches this card's camp, shift, stop, shift times or "
		"arrangement. Remove this block from the lane."
	)]
	if moved:
		parts.append(_("Moved to another card: {0}.").format(
			", ".join(f"{emp} → {card}" for emp, card in sorted(moved.items()))
		))
	if left:
		parts.append(_("Removed as inactive, checked out or on leave: {0}.").format(", ".join(left)))
	if stays:
		parts.append(_("No card today for: {0}. Check their roster before removing.").format(
			", ".join(stays)
		))
	return " ".join(parts)


def _set_replan_flag(card, reason) -> None:
	"""Raise or clear the re-plan flag without touching `modified` when nothing changed."""
	flag = 1 if reason else 0
	if flag == (card.needs_replan or 0) and not reason:
		return
	frappe.db.set_value(
		"Transportation Shipment", card.name,
		{"needs_replan": flag, "replan_reason": reason},
		update_modified=False,
	)
	card.needs_replan = flag


class _SeatCheck:
	"""How many joiners a placed card can take before its bus is over its seats.

	Asks the Route Plan's own trip model - the one its save validates with - so the
	generator can never put on a bus a load the dispatcher could not have saved. A card
	on no plan has no bus to overload.
	"""

	def __init__(self):
		self._rows = {}

	def room(self, card: str, staying: int, wanted: int) -> int:
		places = {
			(row.route_plan, row.vehicle)
			for row in frappe.get_all(
				"Route Plan Assignment",
				filters={"transportation_shipment": card, "route_plan": ["is", "set"], "is_camp_leg": 0},
				fields=["route_plan", "vehicle"],
			)
			if row.vehicle
		}
		if not places:
			return wanted

		# The trip model reads each card's headcount from the shipment, so the trial
		# count is written and put back. It never outlives this call.
		original = frappe.db.get_value("Transportation Shipment", card, "headcount")
		try:
			def fits(extra):
				frappe.db.set_value(
					"Transportation Shipment", card, "headcount", staying + extra, update_modified=False
				)
				return all(self._fits(plan, vehicle) for plan, vehicle in places)

			if not fits(0):
				return 0
			low, high = 0, wanted
			while low < high:
				mid = (low + high + 1) // 2
				if fits(mid):
					low = mid
				else:
					high = mid - 1
			return low
		finally:
			frappe.db.set_value(
				"Transportation Shipment", card, "headcount", original, update_modified=False
			)

	def _fits(self, plan_name: str, vehicle: str) -> bool:
		from one_fm.operations.doctype.route_plan.route_plan import (
			PlanRules,
			_passenger_limits,
			_peak_concurrent_headcount,
			_trip_occupancy,
			get_plan_rows,
		)

		if (plan_name, vehicle) not in self._rows:
			self._rows[(plan_name, vehicle)] = get_plan_rows(plan_name, vehicles=[vehicle])

		limit = _passenger_limits({vehicle}).get(vehicle)
		if not limit:
			return True
		trips = PlanRules(self._rows[(plan_name, vehicle)])._logical_trips()
		return all(_trip_occupancy(trip) <= limit for trip in trips) \
			and _peak_concurrent_headcount(trips) <= limit


def _prune_stale(current_keys: set, keep=None, removed: list | None = None) -> int:
	"""Delete Unassigned shift-generated shipments whose demand disappeared.

	``keep`` spares the cards a run has just reconciled: an unplaced overflow card's
	`#n` key is never produced, but its riders are still today's demand. ``removed``,
	when given, receives each deleted card (name, accommodation, shift, direction).
	"""
	keep = set(keep or ()) | set(_pins().values())
	stale = frappe.get_all(
		"Transportation Shipment",
		filters={"source_doctype": "Operations Shift", "status": "Unassigned"},
		fields=["name", "generation_key", "accommodation", "operations_shift", "aggregated_shifts",
				"trip_direction", "pre_merge_trip_direction"],
	)
	deleted = 0
	for row in stale:
		if row.name in keep:
			continue
		if row.generation_key and row.generation_key not in current_keys:
			try:
				_release_manifest_references(row.name)
				_delete_card(row.name)
				deleted += 1
				if removed is not None:
					removed.append(frappe._dict(
						name=row.name, status="Unassigned", accommodation=row.accommodation,
						shift=row.operations_shift or row.aggregated_shifts,
						direction=_own_direction(frappe._dict(row)),
					))
			except Exception:
				frappe.log_error(frappe.get_traceback(), "Transportation Shipment Prune Error")
	return deleted


def _delete_card(name: str) -> None:
	"""Force-delete a generated card, first moving its overflow cards off it.

	force=True skips Frappe's link check, so without the re-link an overflow card keeps
	Split From / Original Card on the deleted card and its next save fails with "Could
	not find Split From". A manual delete keeps the link check and stays blocked.
	"""
	release_split_lineage(name, frappe.db.get_value("Transportation Shipment", name, "split_parent"))
	frappe.delete_doc("Transportation Shipment", name, ignore_permissions=True, force=True)


def release_site_cards(site: str) -> dict:
	"""Delete a site's Unassigned generated cards; list its Assigned ones.

	Run when a site is switched to Transport Required = No. Overflow cards inherit
	operations_site, so they go too. Manual, ad hoc and Trip Request cards are not touched.
	"""
	deleted = []
	for name in frappe.get_all(
		"Transportation Shipment",
		filters={
			"source_doctype": "Operations Shift",
			"status": "Unassigned",
			"operations_site": site,
			"is_adhoc_journey": 0,
		},
		pluck="name",
		order_by="is_split_overflow desc, creation desc",
	):
		_release_manifest_references(name)
		_delete_card(name)
		deleted.append(name)

	assigned = set(frappe.get_all(
		"Transportation Shipment", filters={"status": "Assigned", "operations_site": site}, pluck="name"
	))
	assigned.update(frappe.get_all(
		"Transportation Shipment",
		filters=[["status", "=", "Assigned"], ["Transportation Shipment Employee", "operation_site", "=", site]],
		pluck="name",
		distinct=True,
	))
	return {"deleted": deleted, "assigned": sorted(assigned)}


def _release_manifest_references(shipment: str) -> None:
	"""Let go of a card the manifest still points at, before it is deleted.

	A compiled manifest row records which Transportation Shipment its riders came from.
	The prune deletes with ``force=True``, which skips link validation - so a pruned card
	left that reference dangling, and from then on the manifest could not be SAVED at
	all: every attempt threw "Could not find Transportation Shipment", which reaches the
	driver page as a 417 and a blank screen.

	Only the provenance link goes. The row keeps its employee, its stop and its
	attendance, because those are facts about the journey rather than about the card the
	demand was generated on.
	"""
	frappe.db.set_value(
		"Transportation Manifest Details",
		{"transportation_shipment": shipment},
		"transportation_shipment", None,
		update_modified=False,
	)


# ─────────────────────────────────────────────────────────────────────────────
# Trip Request → per-camp shipment split (MA 5 - 4)
#
# A single multi-passenger Trip Request can list workers who live in different
# camps. The scheduling canvas needs demand grouped by true physical origin, so
# a Trip Request is fragmented into one Outward + one Return shipment PER camp,
# clustered strictly by the passenger's accommodation_camp, spanning the whole
# from_date→to_date duration block (a standing card, not one per day).
# ─────────────────────────────────────────────────────────────────────────────


def _card_directions(vehicle_retention) -> tuple:
	"""Directions to materialize per camp for a Company Fleet Trip Request (MA-10).

	Vehicle Retention ON collapses the round trip into a single combined Outward
	card (drop-off + immediate return leg); OFF keeps separate Outward and Return
	master cards.
	"""
	return ("Outward",) if vehicle_retention else ("Outward", "Return")


def _trip_request_generation_key(trip_request: str, camp: str, direction: str) -> tuple:
	"""Return (generation_key, pair_group) for a Trip Request camp cluster.

	pair_group is shared by the Outward and Return records of the same camp so
	the canvas can pair them; generation_key adds the direction for idempotency.
	"""
	pair = f"{TRQ_PREFIX}|{trip_request}|{camp}"
	return f"{pair}|{direction}", pair


def _group_passengers_by_camp(trip_request_doc) -> dict:
	"""Cluster a Trip Request's passengers strictly by accommodation_camp.

	Returns an ordered {camp: [passenger_row, ...]} map. Passengers with no
	accommodation_camp are skipped — they have no physical origin to group by,
	so they cannot be materialized as a camp-origin demand card.

	WI-002306: drivers are dropped here too, not only on the shift-generated side. The
	canvas hides a driver card whichever source made it, so leaving one in would produce
	a record the dispatcher can neither see nor plan - worse than not making it.
	"""
	drivers = driver_employees(
		[p.employee_id for p in trip_request_doc.transport_request_passenger if p.employee_id]
	)

	groups = {}
	for passenger in trip_request_doc.transport_request_passenger:
		camp = passenger.accommodation_camp
		if not camp or passenger.employee_id in drivers:
			continue
		groups.setdefault(camp, []).append(passenger)
	return groups


def _write_trip_request_shipment(doc, trip_request_doc, camp, passengers, direction, gen_key, pair_group):
	"""Set header + camp roster on a new or existing Trip Request shipment.

	Header fields the controller does not derive are set here; stop_location,
	per-row routing and headcount are left to the Transportation Shipment
	controller (apply_trip_request_rules / apply_routing_type / calculate_headcount),
	which runs on save and reuses the exact ad-hoc Trip Request rules.
	"""
	doc.source_doctype = TRIP_REQUEST
	doc.source_docname = trip_request_doc.name
	doc.accommodation = camp
	doc.trip_direction = direction
	# Camp → destination is a point-to-point ad-hoc journey.
	doc.routing_type_badge = "Direct"
	doc.is_adhoc_journey = 1
	doc.requires_vehicle_retention = 1 if trip_request_doc.vehicle_retention else 0
	# Times come from the Trip Request; the whole duration block is one card.
	doc.start_time = trip_request_doc.departure_time
	doc.end_time = trip_request_doc.return_time
	doc.from_date = trip_request_doc.from_date
	doc.to_date = trip_request_doc.to_date
	doc.generation_key = gen_key
	doc.pair_group = pair_group

	doc.set("transportation_shipment_employee", [])
	for passenger in passengers:
		# The controller's Direct routing fills accommodation/stop_location/operation_site
		# uniformly from the header, so only the rider identity is set here.
		doc.append("transportation_shipment_employee", {
			"employee_id": passenger.employee_id,
			"employee_name": passenger.employee_name,
		})


def generate_shipments_from_trip_request(trip_request) -> dict:
	"""Split one Trip Request into per-camp shipment cards, retention-aware (MA-10).

	Only Company Fleet trips produce cards; any other transportation method yields
	nothing (and prunes stale Unassigned cards, so amending the method away from
	Company Fleet cleans up). For a Company Fleet trip, Vehicle Retention decides
	how many cards each camp cluster becomes:

	- Retention ON  → a single combined Outward card per camp covering both the
	  drop-off and the immediate return leg (short window / turnaround).
	- Retention OFF → separate Outward and Return master cards per camp (two),
	  for independent daily drops and pickups.

	Idempotent: re-running (e.g. on amend) refreshes still-Unassigned cards and
	prunes Unassigned cards for camps/directions no longer on the request, but
	never touches cards already Assigned to a Route Plan. So flipping retention on
	prunes the now-orphaned Return card, and flipping it off recreates it. Returns
	a summary of what changed.
	"""
	trip_request_doc = (
		trip_request if hasattr(trip_request, "transport_request_passenger")
		else frappe.get_doc(TRIP_REQUEST, trip_request)
	)

	# Non-Company-Fleet trips have no fleet cards; prune any left from a prior
	# submit/amend so switching method away from Company Fleet clears the canvas.
	if trip_request_doc.transportation_method != COMPANY_FLEET:
		deleted = remove_unassigned_shipments_for_trip_request(trip_request_doc.name)
		summary = {"created": 0, "updated": 0, "deleted": deleted, "errors": 0}
		frappe.logger().info(
			f"generate_shipments_from_trip_request[{trip_request_doc.name}]: "
			f"method={trip_request_doc.transportation_method} (skipped) {summary}"
		)
		return summary

	# Vehicle Retention collapses the round trip into one combined Outward card.
	directions = _card_directions(trip_request_doc.vehicle_retention)

	groups = _group_passengers_by_camp(trip_request_doc)

	created = updated = deleted = errors = 0
	current_keys = set()

	for camp, passengers in groups.items():
		for direction in directions:
			try:
				gen_key, pair_group = _trip_request_generation_key(
					trip_request_doc.name, camp, direction
				)
				current_keys.add(gen_key)

				existing = frappe.db.get_value(
					"Transportation Shipment", {"generation_key": gen_key},
					["name", "status"], as_dict=True,
				)

				if not existing:
					doc = frappe.new_doc("Transportation Shipment")
					doc.status = "Unassigned"
					_write_trip_request_shipment(
						doc, trip_request_doc, camp, passengers, direction, gen_key, pair_group
					)
					doc.insert(ignore_permissions=True)
					created += 1
				elif existing.status == "Unassigned":
					doc = frappe.get_doc("Transportation Shipment", existing.name)
					_write_trip_request_shipment(
						doc, trip_request_doc, camp, passengers, direction, gen_key, pair_group
					)
					doc.save(ignore_permissions=True)
					updated += 1
				# Assigned → leave untouched
			except Exception:
				errors += 1
				frappe.log_error(frappe.get_traceback(), "Trip Request Shipment Split Error")

	deleted = _prune_stale_for_trip_request(trip_request_doc.name, current_keys)

	summary = {"created": created, "updated": updated, "deleted": deleted, "errors": errors}
	frappe.logger().info(f"generate_shipments_from_trip_request[{trip_request_doc.name}]: {summary}")
	return summary


def _prune_stale_for_trip_request(trip_request: str, current_keys: set) -> int:
	"""Delete Unassigned camp cards of this Trip Request that no longer apply.

	Scoped to the one Trip Request so it never touches shipments from other Trip
	Requests or from the Operations Shift generator.
	"""
	stale = frappe.get_all(
		"Transportation Shipment",
		filters={
			"source_doctype": TRIP_REQUEST,
			"source_docname": trip_request,
			"status": "Unassigned",
		},
		fields=["name", "generation_key"],
	)
	deleted = 0
	for row in stale:
		if row.generation_key and row.generation_key not in current_keys:
			try:
				_delete_card(row.name)
				deleted += 1
			except Exception:
				frappe.log_error(frappe.get_traceback(), "Trip Request Shipment Prune Error")
	return deleted


def remove_unassigned_shipments_for_trip_request(trip_request: str) -> int:
	"""Delete all still-Unassigned camp cards of a Trip Request (used on cancel).

	Assigned cards are left in place so a cancelled request does not silently
	pull a shipment out from under a Route Plan that already placed it.
	"""
	return _prune_stale_for_trip_request(trip_request, current_keys=set())


# ─────────────────────────────────────────────────────────────────────────────
# Expiry engine (TR 3 - 9)
#
# A multi-day shipment card is only relevant while its event is still running.
# Once the system date crosses the card's to_date (end date), the card is stale
# and must leave the canvas workspace. We flip its status to "Inactive" rather
# than delete it, so the record is preserved for reporting/audit while the canvas
# (which only renders Unassigned + Assigned cards) stops showing it.
# ─────────────────────────────────────────────────────────────────────────────


def deactivate_expired_shipments(as_of: str | None = None) -> int:
	"""Flag shipments whose event window has passed as Inactive.

	Daily scheduler entry point covering both pools:
	- ``Unassigned`` cards expire the day after their own ``to_date``. Standing
	  Operations Shift cards carry no to_date and are never affected (AC2).
	- ``Assigned`` cards (placed on a vehicle) expire once their Route Plan lock
	  window has ended — see ``_expired_assigned_shipments`` — so the block leaves
	  the canvas after the dispatcher's lock End Date (TR-8, AC1). The vehicle
	  frees automatically because the lock-overlap check ignores ended windows.

	Returns the number of shipments deactivated.
	"""
	cutoff_date = getdate(as_of or today())

	# Unassigned cards expire on their own to_date. Blank Date fields can land as
	# NULL or '0000-00-00' in the DB, and the latter slips past a plain SQL
	# "< cutoff" filter, so we re-check in Python with getdate() to reliably
	# exclude standing (undated) cards.
	expired = set()
	for row in frappe.get_all(
		"Transportation Shipment",
		filters={"status": "Unassigned"},
		fields=["name", "to_date"],
	):
		if row.to_date and getdate(row.to_date) < cutoff_date:
			expired.add(row.name)

	# Assigned cards expire once their Route Plan lock window has fully ended.
	expired |= _expired_assigned_shipments(cutoff_date)

	count = 0
	for name in expired:
		try:
			frappe.db.set_value("Transportation Shipment", name, "status", "Inactive")
			count += 1
		except Exception:
			frappe.log_error(frappe.get_traceback(), "Transportation Shipment Expiry Error")

	if count:
		frappe.db.commit()

	frappe.logger().info(f"deactivate_expired_shipments[{cutoff_date}]: deactivated {count}")
	return count


def _expired_assigned_shipments(cutoff_date) -> set:
	"""Return Assigned shipments whose Route Plan lock window has fully ended.

	Each placement's lock lifespan lives in the DATE part of the Route Plan
	Assignment ``start_time``/``end_time`` (the TIME part is the daily trip
	window). The lock end — the DATE the dispatcher set in the canvas modal — is
	authoritative here, mirroring the canvas display gate:

	- A placement is **bounded** when its assignment spans more than one day
	  (``end date > start date``) OR the shipment carries a ``to_date``. It
	  expires once every assignment that references it ends before ``cutoff_date``.
	- A placement is **continuous** (single-day span AND no ``to_date``) and never
	  expires (AC2).
	- An Assigned shipment referenced by no plan row falls back to its own
	  ``to_date``.
	"""
	assigned = frappe.get_all(
		"Transportation Shipment",
		filters={"status": "Assigned"},
		fields=["name", "to_date"],
	)
	if not assigned:
		return set()

	to_date_by = {row.name: row.to_date for row in assigned}

	rows_by = {}
	for r in frappe.get_all(
		"Route Plan Assignment",
		filters={"transportation_shipment": ["in", list(to_date_by)], "is_camp_leg": 0},
		fields=["transportation_shipment", "start_time", "end_time"],
	):
		rows_by.setdefault(r.transportation_shipment, []).append(r)

	expired = set()
	for name, to_date in to_date_by.items():
		rows = rows_by.get(name)
		if not rows:
			# Assigned but no plan row references it — fall back to its to_date.
			if to_date and getdate(to_date) < cutoff_date:
				expired.add(name)
			continue

		ends, is_multiday, parseable = [], False, True
		for r in rows:
			start_date = getdate(str(r.start_time)[:10]) if r.start_time else None
			end_date = getdate(str(r.end_time)[:10]) if r.end_time else None
			if end_date is None:
				parseable = False  # a blank/unparseable end keeps the card live
				break
			ends.append(end_date)
			if start_date and end_date > start_date:
				is_multiday = True

		if not parseable:
			continue

		# Single-day placements with no to_date are open-ended runs — never expire.
		if not is_multiday and not to_date:
			continue

		if max(ends) < cutoff_date:
			expired.add(name)

	return expired
