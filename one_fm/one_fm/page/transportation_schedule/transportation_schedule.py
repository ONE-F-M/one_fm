import frappe
import requests
from frappe import _
from frappe.utils import cint, get_datetime
from one_fm.one_fm.doctype.transportation_manifest.manifest_sync import sync_manifest_details
from one_fm.one_fm.doctype.transportation_manifest.transportation_manifest import (
    off_duty_lookup,
    overnight_return_cards,
)
from one_fm.one_fm.doctype.transportation_shipment.roster_overlay import absent_employees, apply_to_shift_map
from one_fm.one_fm.doctype.vehicle_handover_log.vehicle_handover_log import get_handover_windows
from one_fm.grd.processa import active_instance
from one_fm.operations.doctype.route_plan.route_plan import (
    _card_direction,
    _iso_time_of_day,
    card_rows,
    get_plan_rows,
    live_headcounts,
    row_headcount,
)
from one_fm.one_fm.doctype.transportation_shipment.transportation_shipment import (
    driver_employees,
    qoa_buffer_minutes,
    time_is_blank,
)
from one_fm.overrides.vehicle import passenger_capacity

PICKUP_BUFFER = 10             # minutes
MAX_TRANSIT = 60               # minutes

def get_context(context):
    pass

def _stated_time(*values):
    """The first of these Time values that was actually stated.

    ``or`` cannot be used for this: midnight is ``timedelta(0)`` and therefore falsy,
    so a shift finishing at 00:00 fell through to whatever literal came last in the
    chain.
    """
    for value in values:
        if not time_is_blank(value):
            return value
    return None


def canvas_trip_series(vehicles=None, coords_of=None) -> dict:
    """``{vehicle: "S-9"}`` (or ``"26"``): the series the canvas mints trip names in.

    The number in a trip name is the vehicle's row on the board, and the board's rows
    are exactly the vehicles get_route_planner_data lists: transport_stop_vehicle=1,
    ordered by name, minus any whose Location has no coordinates. This is that list,
    built once, so the canvas and the server cannot disagree about which row a vehicle
    is on. The prefix is "S-" for a Leased vehicle and empty otherwise.

    ``vehicles`` and ``coords_of`` let get_route_planner_data hand over the rows and the
    coordinate cache it has already read, instead of querying them a second time.
    """
    if vehicles is None:
        vehicles = frappe.get_all(
            "Vehicle",
            filters={"transport_stop_vehicle": 1},
            fields=["name", "location", "one_fm_vehicle_category"],
            order_by="name asc",
        )
    coords_of = coords_of or get_coords

    series = {}
    position = 0
    for v in vehicles:
        if not coords_of("Location", v.location):
            continue
        position += 1
        prefix = "S-" if v.one_fm_vehicle_category == "Leased" else ""
        series[v.name] = f"{prefix}{position}"
    return series


def _batched_coords_cache():
    """A per-call coordinates cache that can be filled for many places at once.

    The returned function answers ``(doctype, name)`` like get_coords, remembering the
    answer. Its ``prime(locations, accommodations)`` fills the cache with two queries
    (Accommodation, then Location) however many places are named, so a page with a
    hundred cards does not run a hundred lookups. A place that cannot be resolved by
    the batch is left uncached, so get_coords still answers it exactly as before.
    """
    cache = {}

    def get_coords_cached(doctype, name):
        key = (doctype, name)
        if key not in cache:
            cache[key] = get_coords(doctype, name)
        return cache[key]

    def prime(locations=(), accommodations=()):
        locs = {l for l in locations if l and ("Location", l) not in cache}
        accs = {a for a in accommodations if a and ("Accommodation", a) not in cache}
        acc_stop = {}
        if accs:
            for r in frappe.get_all(
                "Accommodation",
                filters={"name": ["in", list(accs)]},
                fields=["name", "transport_stop_location"],
            ):
                acc_stop[r.name] = r.transport_stop_location
                if r.transport_stop_location and ("Location", r.transport_stop_location) not in cache:
                    locs.add(r.transport_stop_location)
        if locs:
            for r in frappe.get_all(
                "Location",
                filters={"name": ["in", list(locs)]},
                fields=["name", "latitude", "longitude"],
            ):
                cache[("Location", r.name)] = (
                    (float(r.latitude), float(r.longitude)) if r.latitude and r.longitude else None
                )
        for a in accs:
            if a not in acc_stop or not acc_stop[a]:
                cache[("Accommodation", a)] = None
            elif ("Location", acc_stop[a]) in cache:
                cache[("Accommodation", a)] = cache[("Location", acc_stop[a])]

    get_coords_cached.prime = prime
    return get_coords_cached


@frappe.whitelist()
def get_route_planner_data():
    try:
        import pytz
        from datetime import timedelta

        # ── Time bounds ──
        tz_name = frappe.db.get_single_value("System Settings", "time_zone") or "UTC"
        site_tz = pytz.timezone(tz_name)
        local_today_start = site_tz.localize(frappe.utils.get_datetime(frappe.utils.today() + " 00:00:00")) - timedelta(hours=3)
        local_today_end   = site_tz.localize(frappe.utils.get_datetime(frappe.utils.today() + " 23:59:59")) + timedelta(hours=3)
        global_start_utc  = local_today_start.astimezone(pytz.utc).replace(tzinfo=None)
        global_end_utc    = local_today_end.astimezone(pytz.utc).replace(tzinfo=None)

        def fmt(dt):
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        _utc_memo = {}

        def to_utc(dt_str):
            # Cards share a handful of shift times, so each distinct string is
            # converted once per call.
            if dt_str not in _utc_memo:
                dt = frappe.utils.get_datetime(f"{frappe.utils.today()} {dt_str}")
                _utc_memo[dt_str] = site_tz.localize(dt).astimezone(pytz.utc).replace(tzinfo=None)
            return _utc_memo[dt_str]

        # ── Coords cache (avoid repeated DB lookups for same Location) ──
        get_coords_cached = _batched_coords_cache()
        prime_coords = get_coords_cached.prime

        # ── 1. Vehicles (batch queries) ──
        transport_vehicles = frappe.get_all("Vehicle",
            filters={"transport_stop_vehicle": 1},
            fields=["name", "license_plate", "location", "seats", "custom_max_passenger_capacity",
                    "custom_includes_driver_seat", "one_fm_vehicle_type", "make", "model", "employee",
                    "one_fm_vehicle_category"],
            order_by="name asc"
        )

        # Batch-fetch driver names in one query
        emp_ids_for_drivers = [v.employee for v in transport_vehicles if v.employee]
        driver_map = {}
        if emp_ids_for_drivers:
            for row in frappe.get_all("Employee",
                filters={"name": ["in", emp_ids_for_drivers]},
                fields=["name", "employee_name"]
            ):
                driver_map[row.name] = row.employee_name

        # Batch-fetch accommodation labels for vehicle locations in one query
        veh_locations = list({v.location for v in transport_vehicles if v.location})
        veh_acc_map = {}
        if veh_locations:
            for row in frappe.get_all("Accommodation",
                filters={"transport_stop_location": ["in", veh_locations]},
                fields=["transport_stop_location", "accommodation"]
            ):
                veh_acc_map[row.transport_stop_location] = row.accommodation

        MAHBOULA_LABELS = {"Mahboula 3", "Mahboula 12", "Mahboula 13", "Mahboula 15"}

        # The row number the canvas puts in a trip name - the same helper the server
        # uses to repair a name, so the two cannot disagree.
        prime_coords(locations=[v.location for v in transport_vehicles])
        trip_series = canvas_trip_series(transport_vehicles, get_coords_cached)

        vehicles = []
        for v in transport_vehicles:
            coords = get_coords_cached("Location", v.location)
            if not coords:
                continue

            driver_name = driver_map.get(v.employee, "—") if v.employee else "—"
            acc_name = veh_acc_map.get(v.location, v.location)
            if acc_name in MAHBOULA_LABELS:
                acc_name = "Mahboula Camp"

            vehicles.append({
                "id":            v.name,
                "label":         v.name,
                "license_plate": v.license_plate or "",
                # the lane header and the details panel identify a vehicle
                # as "<plate>, <model>", so the model rides along with the plate.
                "model":         v.model or "",
                "driver":        driver_name,
                "seats":         v.seats or 0,
                # the passenger limit the canvas holds a drop to. Whether
                # "seats" counts the driver is per vehicle, so the fleet record
                # answers it rather than the page assuming.
                "max_passenger_capacity": passenger_capacity(v.seats, v.custom_includes_driver_seat),
                "type":          v.one_fm_vehicle_type or "—",
                "make":          v.make or "—",
                "accommodation": acc_name,
                "location":      v.location,
                "coords":        {"lat": coords[0], "lng": coords[1]},
                "is_leased":     v.one_fm_vehicle_category == "Leased",
                # The series a trip name on this lane is minted in ("S-9", "26").
                "trip_series":   trip_series[v.name],
            })

        # ── 2. Shipment cards (materialized in the backend) ──
        # Cards are now generated by
        # shipment_generator.generate_transportation_shipments and stored as
        # Transportation Shipment records; we read them here instead of
        # recomputing the accommodation/shift demand on every page load.
        shipment_cards = _build_transportation_shipment_cards(
            fmt, to_utc, get_coords_cached, timedelta
        )

        # ── 3. Driver handover windows ──
        # Who is actually driving each vehicle, and when. The canvas labels every block
        # with the driver holding the vehicle at that hour, falling back to the permanent
        # custodian outside every handover window.
        def local_to_utc_iso(dt):
            local_dt = site_tz.localize(frappe.utils.get_datetime(dt))
            return fmt(local_dt.astimezone(pytz.utc).replace(tzinfo=None))

        handover_windows = {}
        raw_windows = get_handover_windows(
            [v["id"] for v in vehicles],
            local_today_start.replace(tzinfo=None),
            local_today_end.replace(tzinfo=None),
        )
        for vehicle_id, windows in raw_windows.items():
            handover_windows[vehicle_id] = [
                {
                    "start":       local_to_utc_iso(w["start"]),
                    "end":         local_to_utc_iso(w["end"]),
                    "driver_name": w["driver_name"],
                }
                for w in windows
            ]

        return {
            "status":            "ok",
            "date":              frappe.utils.today(),
            "global_start":      fmt(global_start_utc),
            "global_end":        fmt(global_end_utc),
            "vehicles":          vehicles,
            "shipment_cards":    shipment_cards,
            # The driver's report-time buffer, so the block drawer can print QOA without
            # a second round trip.
            "qoa_buffer_minutes": qoa_buffer_minutes(),
            "handover_windows":  handover_windows
        }

    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "Route Planner Data Error")
        return {"status": "error", "message": str(e)}


@frappe.whitelist()
def optimize_transportation_routes():
    try:
        config = frappe.get_single("Route Optimization API Configuration")
        if not config.enabled:
            frappe.msgprint(_("Route Optimization API is disabled in configuration."))
            return
            
        nested_map = get_grouped_employees_by_accommodation()
        
        if not nested_map:
            frappe.log_error("No active shifts or employees found for route optimization", "Route Optimization")
            return
            
        import pytz
        from datetime import timedelta
        site_tz = pytz.timezone(frappe.db.get_single_value("System Settings", "time_zone") or "UTC")
        local_today_start = site_tz.localize(frappe.utils.get_datetime(frappe.utils.today() + " 00:00:00")) - timedelta(hours=3)
        local_today_end = site_tz.localize(frappe.utils.get_datetime(frappe.utils.today() + " 23:59:59")) + timedelta(hours=3)
        
        global_start_utc = local_today_start.astimezone(pytz.utc).replace(tzinfo=None)
        global_end_utc = local_today_end.astimezone(pytz.utc).replace(tzinfo=None)
        global_bounds = (global_start_utc, global_end_utc)

        shipments, swap_keys, pair_labels, shipment_employees, shipment_site_locations, shipment_shift_names = build_shipments_from_nested_map(nested_map, config, global_bounds)

        results = process_accommodations(
            shipments,
            swap_keys,
            shipment_employees,
            shipment_site_locations,
            shipment_shift_names,
            pair_labels,
            global_bounds,
        )
        
        return results
        
    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "Route Optimization API Error")
        return {"status": "error", "message": str(e)}

def sites_without_transport() -> set:
    """Operations Sites marked Transport Required = No. Blank counts as Yes."""
    return set(frappe.get_all("Operations Site", filters={"transport_required": "No"}, pluck="name"))


def get_grouped_employees_by_accommodation(skipped: dict | None = None, on_date=None,
        skipped_sites: dict | None = None) -> dict:
    """{camp key: {"lookup_id", "shifts": {shift: [employee]}}} for the riders of ``on_date`` (today).

    Demand comes from that day's Working Employee Schedule rows, not the master Employee.shift.
    ``skipped`` collects ``{employee: reason}`` for every Active employee dropped here.
    ``skipped_sites`` collects ``{site: [employee]}`` for riders of sites that need no transport.
    """
    def skip(emp_ids, reason):
        if skipped is not None:
            for emp in emp_ids:
                skipped[emp] = reason

    # 1. Fetch all active Operations Shift entries
    active_shifts = frappe.get_all("Operations Shift", filters={"status": "Active"}, fields=["name", "site"])
    shift_names = [s.name for s in active_shifts]

    # 2. Today's rostered shift per Active employee: Working rows only, Basic over Over-Time.
    #    Day Off, leave and every other availability get no seat. All rows are read so the
    #    skip reason can tell a day off from no row at all.
    from one_fm.one_fm.page.transportation_schedule.traceability_matrix import _roster_row

    active = set(shift_names)
    rows_of = {}
    for row in frappe.get_all("Employee Schedule",
        filters={"date": on_date or frappe.utils.today()},
        fields=["employee", "shift", "employee_availability", "roster_type"]
    ):
        rows_of.setdefault(row.employee, []).append(row)

    emp_shift_map = {}
    for emp in frappe.get_all("Employee", filters={"status": "Active"}, pluck="name"):
        rows = rows_of.get(emp, [])
        row = _roster_row(rows)
        if not row and rows:
            skip([emp], _("Day off applied ({0})").format(rows[0].employee_availability))
        elif not row or not row.shift:
            skip([emp], _("No roster entry"))
        elif row.shift not in active:
            skip([emp], _("Rostered shift {0} is not Active").format(row.shift))
        else:
            emp_shift_map[emp] = row.shift

    if not emp_shift_map:
        return {}

    # The overlay drops anyone on approved leave or being relieved, and files a reliever
    # under the shift they cover. It is resolved per date and stored nowhere.
    rostered = set(emp_shift_map)
    covers = {}
    emp_shift_map = apply_to_shift_map(emp_shift_map, on_date, covers=covers)
    if skipped is not None:
        for emp in emp_shift_map:
            skipped.pop(emp, None)
        dropped = rostered - set(emp_shift_map)
        on_leave = absent_employees(on_date, dropped) if dropped else {}
        for emp in dropped:
            skipped[emp] = _("On approved leave") if emp in on_leave else _("Day off applied (covered by a reliever)")

    # After the overlay, so a reliever is judged by the site of the shift they cover.
    no_transport = sites_without_transport()
    if no_transport:
        shift_site = {s.name: s.site for s in active_shifts}
        for emp, shift in list(emp_shift_map.items()):
            site = shift_site.get(shift)
            if site in no_transport:
                skip([emp], _("Site {0} does not need transport (Transport Required = No)").format(site))
                if skipped_sites is not None:
                    skipped_sites.setdefault(site, []).append(emp)
                del emp_shift_map[emp]

    emp_ids = list(emp_shift_map)
    if not emp_ids:
        return {}

    # 3. The latest IN row per employee, read the way the Traceability Matrix reads it.
    #    A checked-out row means the employee has left the camp and needs no bus.
    from one_fm.one_fm.page.transportation_schedule.traceability_matrix import _latest_checkins

    # A reliever takes the seat of the person they cover, on that person's card: when the
    # covered person has an open IN row the reliever is filed under THAT accommodation
    # (a copy of the row, so nobody else's row changes), whichever camp the reliever
    # sleeps in. Otherwise the reliever's own row decides.
    covered_ids = {covers[e] for e in emp_ids if covers.get(e)}
    latest = _latest_checkins(emp_ids + [c for c in covered_ids if c not in emp_shift_map])

    def _open(row):
        return bool(row and row.accommodation and not row.checked_out)

    checkin_rows = []
    for emp in emp_ids:
        covered_row = latest.get(covers.get(emp))
        own_row = latest.get(emp)
        if _open(covered_row):
            checkin_rows.append(frappe._dict(covered_row, employee=emp))
        elif _open(own_row):
            checkin_rows.append(own_row)
    housed = {row.employee for row in checkin_rows}
    skip([e for e in emp_ids if e not in housed], _("No open accommodation check-in"))

    if not checkin_rows:
        # Log once instead of per-employee to avoid thousands of Error Log entries
        frappe.log_error(
            f"No employees (out of {len(emp_ids)}) have Accommodation Checkin Checkout (IN) records",
            "Route Optimization"
        )
        return {}

    # 4. Bulk-fetch accommodation labels
    acc_ids = list({r.accommodation for r in checkin_rows if r.accommodation})
    acc_labels = {}
    if acc_ids:
        for row in frappe.get_all("Accommodation",
            filters={"name": ["in", acc_ids]},
            fields=["name", "accommodation"]
        ):
            acc_labels[row.name] = row.accommodation

    MAHBOULA_LABELS = {"Mahboula 3", "Mahboula 12", "Mahboula 13", "Mahboula 15"}
    mahboula_id = _mahboula_lookup_id(MAHBOULA_LABELS)

    # 5. Build accommodation → employees map
    accommodation_map = {}
    for row in checkin_rows:
        acc_id = row.accommodation
        acc_label = acc_labels.get(acc_id)
        if not acc_label:
            skip([row.employee], _("Accommodation {0} not found").format(acc_id))
            continue

        is_mahboula = acc_label in MAHBOULA_LABELS
        acc_key = "Mahboula Camp" if is_mahboula else acc_id

        if acc_key not in accommodation_map:
            accommodation_map[acc_key] = {
                # Part of every Mahboula generation_key, so it must not follow row order.
                "lookup_id": mahboula_id if is_mahboula else acc_id,
                "employees": []
            }

        emp_name = row.employee
        if emp_name in emp_shift_map:
            accommodation_map[acc_key]["employees"].append(
                frappe._dict({"name": emp_name, "shift": emp_shift_map[emp_name]})
            )

    # 6. Filter to accommodations with transport_stop_location and group by shift
    acc_keys_to_check = list({d["lookup_id"] for d in accommodation_map.values()})
    acc_stop_map = {}
    if acc_keys_to_check:
        for row in frappe.get_all("Accommodation",
            filters={"name": ["in", acc_keys_to_check], "transport_stop_location": ["is", "set"]},
            fields=["name", "transport_stop_location"]
        ):
            acc_stop_map[row.name] = row.transport_stop_location

    nested_map = {}
    for acc_key, data in accommodation_map.items():
        lookup_id = data["lookup_id"]
        if lookup_id not in acc_stop_map:
            skip([e.name for e in data["employees"]], _("No stop location: camp {0} has no transport stop").format(lookup_id))
            continue

        nested_map[acc_key] = {
            "lookup_id": lookup_id,
            "shifts": {}
        }
        for emp in data["employees"]:
            shift = emp.shift
            if shift not in nested_map[acc_key]["shifts"]:
                nested_map[acc_key]["shifts"][shift] = []
            nested_map[acc_key]["shifts"][shift].append(emp.name)

    return nested_map


def _mahboula_lookup_id(labels: set) -> str | None:
    """The one accommodation every Mahboula camp is keyed under.

    The id the live shift cards already carry in their generation_key, so a run never
    re-keys them; the lowest name only when no card carries one.
    """
    from collections import Counter

    ids = frappe.get_all("Accommodation", filters={"accommodation": ["in", list(labels)]}, pluck="name")
    if not ids:
        return None
    counts = Counter()
    for key in frappe.get_all(
        "Transportation Shipment",
        filters={
            "source_doctype": "Operations Shift",
            "status": ["in", ["Unassigned", "Assigned"]],
            "generation_key": ["like", "OPS|%"],
        },
        pluck="generation_key",
    ):
        parts = key.split("|")
        if len(parts) > 1 and parts[1] in ids:
            counts[parts[1]] += 1
    if counts:
        return min(counts, key=lambda acc: (-counts[acc], acc))
    return min(ids)


def build_shipments_from_nested_map(nested_map: dict, config: object, global_bounds: tuple) -> tuple:
    shipments_by_accommodation = {}
    all_swap_keys = []
    all_pair_labels = []
    all_shipment_employees = {}
    all_shipment_site_locations = {} 
    all_shipment_shift_names = {}

    pickup_window_buffer = 10
    penalty_cost = config.penalty_cost or 1000000

    for acc_name, data in nested_map.items():
        shipments = []
        lookup_id = data["lookup_id"]
        shifts_dict = data["shifts"]
        
        acc_coords = get_coords("Accommodation", lookup_id)
        if not acc_coords:
            continue

        olm_groups = {}

        for shift_name, employee_list in shifts_dict.items():
            shift_doc = frappe.get_doc("Operations Shift", shift_name)
            operations_site = shift_doc.site
            headcount = len(employee_list)

             # ── Resolve site location label from Operations Site ──
            site_location = frappe.db.get_value("Operations Site", operations_site, "site_location") or operations_site

            one_site_many_locations = frappe.get_all("Site Transport Stop Location",
                filters={"site_arrangement": "One Site Many Locations", "site": operations_site},
                fields=["name"]
            )

            all_osm_locations = []
            for osm in one_site_many_locations:
                osm_doc = frappe.get_doc("Site Transport Stop Location", osm.name)
                for row in osm_doc.transport_stop_locations:
                    coords = get_coords("Location", row.location)
                    if coords:
                        all_osm_locations.append({"name": row.location, "coords": coords})

            if all_osm_locations:
                num_locs = len(all_osm_locations)
                base_h = headcount // num_locs
                extra_h = headcount % num_locs
                emp_idx  = 0

                for i, loc in enumerate(all_osm_locations):
                    current_h = base_h + (1 if i < extra_h else 0)
                    loc_employees = employee_list[emp_idx:emp_idx + current_h]
                    emp_idx      += current_h                                    
                    if current_h > 0:
                        shipments.extend(create_shipment_pair(
                            acc_name, shift_doc, loc["name"], acc_coords, loc["coords"],
                            current_h, pickup_window_buffer, penalty_cost, global_bounds,
                            swap_keys_out=all_swap_keys,
                            pair_labels_out=all_pair_labels,
                            employees_out=all_shipment_employees,
                            employee_list=loc_employees,
                            site_location_out=all_shipment_site_locations, 
                            site_location=site_location,             
                            shift_name_out=all_shipment_shift_names
                        ))

            one_location_many_sites = frappe.db.sql("""
                SELECT parent FROM `tabLocation To Site Mapping` WHERE sites = %s
            """, (operations_site,), as_dict=True)

            for olm in one_location_many_sites:
                olm_doc = frappe.get_doc("Site Transport Stop Location", olm.parent)
                if olm_doc.site_arrangement != "One Location Many Sites":
                    continue
                
                stop_location = olm_doc.transport_stop_location
                start_dt = frappe.utils.get_datetime(f"2000-01-01 {shift_doc.start_time}")
                time_key = start_dt.hour
                
                group_key = (stop_location, time_key)
                if group_key not in olm_groups:
                    olm_groups[group_key] = {"shifts": [], "headcount": 0, "employees": []}
                
                olm_groups[group_key]["shifts"].append(shift_doc)
                olm_groups[group_key]["headcount"] += headcount
                olm_groups[group_key]["employees"].extend(employee_list)

        for group_key, data in olm_groups.items():
            stop_location, time_key = group_key
            stop_coords = get_coords("Location", stop_location)
            if not stop_coords:
                continue
            
            shifts = data["shifts"]

             # ── Use actual shift names instead of pseudo name ──
            real_shift_names = " · ".join(sorted(set(s.name for s in shifts)))

            # ── Resolve all site locations for this group ──
            site_locations = list({
                frappe.db.get_value("Operations Site", s.site, "site_location") or s.site
                for s in shifts
            })
            site_location_str = " · ".join(sorted(site_locations))

            earliest_start = min(s.start_time for s in shifts)
            latest_end = max(s.end_time for s in shifts)
            pseudo_shift = frappe._dict({
                "name": f"Grouped_{stop_location}_{time_key}",
                "start_time": earliest_start,
                "end_time": latest_end
            })
            
            shipments.extend(create_shipment_pair(
                acc_name, pseudo_shift, stop_location, acc_coords, stop_coords,
                data["headcount"], pickup_window_buffer, penalty_cost, global_bounds,
                swap_keys_out=all_swap_keys,
                pair_labels_out=all_pair_labels,
                employees_out=all_shipment_employees,
                employee_list=data["employees"],
                site_location_out=all_shipment_site_locations, 
                site_location=site_location_str ,
                shift_name_out=all_shipment_shift_names,
                shift_name_override=real_shift_names             
            ))

        all_tuples = sorted(shipments, key=lambda x: x[1])
        
        batches = []
        if all_tuples:
            current_batch = [all_tuples[0][0]]
            for i in range(1, len(all_tuples)):
                prev_time = all_tuples[i-1][1]
                curr_time = all_tuples[i][1]
                
                from datetime import timedelta
                if curr_time - prev_time > timedelta(hours=2):
                    batches.append(current_batch)
                    current_batch = [all_tuples[i][0]]
                else:
                    current_batch.append(all_tuples[i][0])
            batches.append(current_batch)
            
        shipments_by_accommodation[acc_name] = batches
    
    all_emp_ids  = {eid for emps in all_shipment_employees.values() for eid in emps}
    emp_name_map = {
        e.name: {"employee_name": e.employee_name, "cell_number": e.cell_number or ""}
        for e in frappe.get_all("Employee",
            filters={"name": ["in", list(all_emp_ids)]},
            fields=["name", "employee_name", "cell_number"]
        )
    }
    shipment_employees_named = {
        label: [
            {"name": emp_name_map.get(eid, {}).get("employee_name", eid), "mobile": emp_name_map.get(eid, {}).get("cell_number", "")}
            for eid in eids
        ]
        for label, eids in all_shipment_employees.items()
    }

    return shipments_by_accommodation, all_swap_keys, all_pair_labels, shipment_employees_named, all_shipment_site_locations, all_shipment_shift_names

def create_shipment_pair(acc_name, shift, stop_location, acc_coords, stop_coords,
                          headcount, pickup_window_buffer, penalty_cost, global_bounds,
                          swap_keys_out=None, pair_labels_out=None, 
                          employees_out=None, employee_list=None,
                          site_location_out=None, site_location=None, shift_name_out=None,  shift_name_override=None):
    from frappe.utils import get_datetime
    from datetime import timedelta
    import pytz

    global_start, global_end = global_bounds

    def to_utc(dt_str):
        dt = get_datetime(f"{frappe.utils.today()} {dt_str}")
        site_tz = pytz.timezone(frappe.db.get_single_value("System Settings", "time_zone") or "UTC")
        dt_local = site_tz.localize(dt)
        return dt_local.astimezone(pytz.utc).replace(tzinfo=None)

    start_time_utc = to_utc(shift.start_time)
    end_time_utc = to_utc(shift.end_time)

    def fmt(dt):
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    shipment_base = {
        "loadDemands": {"seats": {"amount": headcount}},
        "penaltyCost": penalty_cost
    }

    boarding_duration = f"{max(headcount * 5, 30)}s"

    shipments = []

    expected_arrival = getattr(shift, "expected_arrival_time_at_site", None)
    if expected_arrival and str(expected_arrival) != str(shift.start_time):
        effective_start_utc = to_utc(expected_arrival)
        outbound_start = effective_start_utc   # buffer already baked in — use as-is
        outbound_end   = effective_start_utc
    else:
        effective_start_utc = start_time_utc
        outbound_start = start_time_utc - timedelta(minutes=PICKUP_BUFFER)
        outbound_end   = start_time_utc

    # ── OUTBOUND ─────────────────────────────────────────────────────────────
    # Employees must arrive at site by shift start_time.
    outbound_pickup_hard_start = outbound_start - timedelta(minutes=MAX_TRANSIT)

    if outbound_start < global_start: outbound_start = global_start
    if outbound_end > global_end: outbound_end = global_end

    outbound_swap_key = f"{stop_location}_{outbound_end.strftime('%H')}00_OUT"
    return_swap_key_pair = f"{stop_location}_{outbound_end.strftime('%H')}00_RET"
    outbound_label = f"{acc_name}_{shift.name}_{stop_location}_OUTBOUND"

    outbound = shipment_base.copy()
    outbound.update({
        "label": outbound_label,
        "shipmentType": outbound_swap_key,
        "pickups": [{
            "arrivalLocation": {"latitude": acc_coords[0], "longitude": acc_coords[1]},
            "timeWindows": [{
                "startTime": fmt(outbound_pickup_hard_start)
            }],
            "duration": boarding_duration
        }],
        "deliveries": [{
            "arrivalLocation": {"latitude": stop_coords[0], "longitude": stop_coords[1]},
            "duration": boarding_duration,
            "timeWindows": [{
                "softStartTime": fmt(outbound_start),
                "startTime":     fmt(outbound_start),
                "softEndTime":   fmt(outbound_end),
                "costPerHourBeforeSoftStartTime": 10000, # to prevent idling
                "costPerHourAfterSoftEndTime":    10000, # to prevent idling
            }]
        }]
    })
    if swap_keys_out is not None:
        swap_keys_out.append((outbound_swap_key, return_swap_key_pair))

    shipments.append((outbound, effective_start_utc))


    # ── RETURN ────────────────────────────────────────────────────────────────
    # Employees leave the site after shift end_time.
    return_start = end_time_utc
    return_end = end_time_utc + timedelta(minutes=PICKUP_BUFFER)
    return_delivery_hard_end = return_start + timedelta(minutes=MAX_TRANSIT)

    if return_start < global_start: return_start = global_start
    if return_end > global_end: return_end = global_end

    return_swap_key = f"{stop_location}_{return_start.strftime('%H')}00_RET"
    outbound_swap_key_pair = f"{stop_location}_{return_start.strftime('%H')}00_OUT"
    return_label = f"{acc_name}_{shift.name}_{stop_location}_RETURN"

    SITE_PICKUP_DEADLINE_MINUTES = 20
    return_pickup_hard_end = return_start + timedelta(minutes=SITE_PICKUP_DEADLINE_MINUTES)

    ret = shipment_base.copy()
    ret.update({
        "label": return_label,
        "shipmentType": return_swap_key,
        "pickups": [{
            "arrivalLocation": {"latitude": stop_coords[0], "longitude": stop_coords[1]},
            "timeWindows": [{
                "startTime":   fmt(return_start),
                "endTime":     fmt(return_pickup_hard_end),
                "softEndTime": fmt(return_end),
                "costPerHourAfterSoftEndTime": 1500
            }],
            "duration": boarding_duration
        }],
        "deliveries": [{
            "arrivalLocation": {"latitude": acc_coords[0], "longitude": acc_coords[1]},
            "duration": boarding_duration,
            "timeWindows": [{
                "endTime": fmt(return_delivery_hard_end)
            }]
        }]
    })
    if swap_keys_out is not None:
        swap_keys_out.append((outbound_swap_key_pair, return_swap_key))
    shipments.append((ret, end_time_utc))

    if pair_labels_out is not None:
        pair_labels_out.append((outbound_label, return_label))

    if employees_out is not None and employee_list is not None:
        employees_out[outbound_label] = employee_list
        employees_out[return_label]   = employee_list
    
    if site_location_out is not None and site_location is not None:
        site_location_out[outbound_label] = site_location
        site_location_out[return_label]   = site_location
    
    if shift_name_out is not None:
        shift_name_out[outbound_label] = shift.name
        shift_name_out[return_label]   = shift.name
    
    if shift_name_out is not None:
        display_shift_name = shift_name_override or shift.name
        shift_name_out[outbound_label] = display_shift_name
        shift_name_out[return_label]   = display_shift_name

    return shipments

def get_coords(doctype: str, name: str) -> tuple | None:
    """
    Returns (latitude, longitude) for a given record.
    
    - For "Accommodation": follows the transport_stop_location link to a Location
      record and retrieves its latitude/longitude directly.
    - For "Location": reads the latitude and longitude fields directly on the record.
    """

    if doctype == "Accommodation":
        # Follow the transport_stop_location link field to get the actual Location record
        stop_location = frappe.db.get_value("Accommodation", name, "transport_stop_location")
        if not stop_location:
            return None
        # Recursively resolve the Location record's coordinates
        return get_coords("Location", stop_location)

    elif doctype == "Location":
        lat, lng = frappe.db.get_value("Location", name, ["latitude", "longitude"])
        if lat and lng:
            return float(lat), float(lng)

    return None

def process_accommodations(shipments_dict: dict, swap_keys: set, shipment_employees, shipment_site_locations, shipment_shift_names, pair_labels,
                           global_bounds: tuple) -> list:
    results = []
    global_start_utc, global_end_utc = global_bounds
    
    all_shipments = []
    all_vehicles, vehicle_meta = build_vehicle_list(global_bounds)

    for acc_name, batches in shipments_dict.items():
        for shipments in batches:
            all_shipments.extend(shipments)
    
    # ── Add one rest shipment per vehicle ────────────────────────────────
    rest_shipments = build_rest_shipments(all_vehicles, global_bounds)
    all_shipments.extend(rest_shipments)

    if not all_shipments or not all_vehicles:
        return results

    present_types = {s["shipmentType"] for s in all_shipments if "shipmentType" in s}

    seen_pairs = set()
    swap_requirements = []

    for out_key, ret_key in swap_keys:
        pair = (out_key, ret_key)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)

        if out_key not in present_types or ret_key not in present_types:
            continue

        swap_requirements.append({
            "requiredShipmentTypeAlternatives": [ret_key],
            "dependentShipmentTypes": [out_key],
            "requirementMode": "PERFORMED_BY_SAME_VEHICLE"
        })

    payload = {
        "model": {
            "shipments": all_shipments,
            "vehicles": all_vehicles,
            "shipmentTypeRequirements": swap_requirements,
            "globalStartTime": global_start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "globalEndTime": global_end_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        }
    }

    response = call_route_optimization_api(payload)

    return response

def build_rest_shipments(vehicles: list, global_bounds: tuple) -> list:
    """
    Creates one mandatory rest shipment per vehicle, tied to that vehicle
    exclusively via allowedVehicleIndices. The optimizer decides where in
    the day to slot the rest — it will always be at the vehicle's depot
    (accommodation) since that's the only location given.
    """
    global_start_utc, global_end_utc = global_bounds
    rest_shipments = []

    for i, vehicle in enumerate(vehicles):
        depot_location = vehicle.get("startLocation")
        if not depot_location:
            continue

        rest_shipments.append({
            "label": f"{vehicle['label']}_REST",
            "loadDemands": {"seats": {"amount": 0}},
            "penaltyCost": 9999999,          # effectively mandatory
            "allowedVehicleIndices": [i],     # binds rest to this vehicle only
            "pickups": [{
                "arrivalLocation": depot_location,
                "duration": "18000s",         # 5 hours
                "timeWindows": [{
                    "startTime": global_start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endTime":   global_end_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                }]
            }]
        })

    return rest_shipments

def build_vehicle_list(global_bounds: tuple) -> tuple: 
    config = frappe.get_single("Route Optimization API Configuration")
    global_start_utc, global_end_utc = global_bounds

    transport_vehicles = frappe.get_all("Vehicle",
        filters={"transport_stop_vehicle": 1},
        fields=["name", "location", "seats", "custom_includes_driver_seat",
                "one_fm_vehicle_type", "make", "employee"],
        order_by="name asc"
    )

    vehicles = []
    vehicle_meta = {}
    today_start = global_start_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    today_end   = global_end_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    for v in transport_vehicles:
        coords = get_coords("Location", v.location)
        if not coords:
            continue

        start_end_coords = {"latitude": coords[0], "longitude": coords[1]}

        MAHBOULA_LABELS = {"Mahboula 3", "Mahboula 12", "Mahboula 13", "Mahboula 15"}

        acc_name = frappe.db.get_value("Accommodation", 
            {"transport_stop_location": v.location}, 
            "accommodation"
            ) or v.location   # fallback to raw location name if no match
        
        if acc_name in MAHBOULA_LABELS:
            acc_name = "Mahboula Camp"

        vehicles.append({
            "label": v.name,
            "startLocation": start_end_coords,
            "endLocation":   start_end_coords,
            "loadLimits":    {"seats": {"maxLoad": max(passenger_capacity(v.seats, v.custom_includes_driver_seat), 1)}},
            "startTimeWindows": [{"startTime": today_start}],
            "endTimeWindows":   [{"endTime":   today_end}],
            "fixedCost":        config.fixed_cost or 0,
            "costPerKilometer": config.cost_per_kilometer or 0,
            "costPerHour":      config.cost_per_hour or 0,
            "travelMode":       "DRIVING"
        })

        driver_name = "—"
        if v.employee:
            driver_name = frappe.db.get_value("Employee", v.employee, "employee_name") or "—"

        vehicle_meta[v.name] = {
            "type":   v.one_fm_vehicle_type or "—",
            "make":   v.make or "—",
            "seats":  v.seats or "—",
            "driver": driver_name,
            "location":      v.location or "—",
            "accommodation": acc_name 
        }

    return vehicles, vehicle_meta

def call_route_optimization_api(payload: dict) -> dict | None:
    try:
        # Get credentials from a secure place or site_config
        api_key = frappe.conf.get("google_route_optimization_api_key")
        project_id = frappe.conf.get("google_project_id")
        
        if not api_key or not project_id:
            frappe.log_error("Google API Key or Project ID missing in site_config", "Route Optimization")
            return {"status": "error", "message": "Credentials missing"}

        url = f"https://routeoptimization.googleapis.com/v1/projects/{project_id}:optimizeTours"
        
        headers = {
            "X-Goog-Api-Key": api_key,
            "Content-Type": "application/json"
        }
        
        response = requests.post(url, json=payload, headers=headers)
        response.raise_for_status()
        
        return response.json()
    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "Route Optimization API Call Failed")
        return None


# ── Persistence: save / load route planner assignments (DocType-based) ─────

def _route_plan_exists():
    """Check if Route Plan DocType has been migrated."""
    try:
        return frappe.db.exists("DocType", "Route Plan") and frappe.db.exists("DocType", "Route Plan Assignment")
    except Exception:
        return False


@frappe.whitelist()
def get_route_plans():
    """Return all Route Plans for the plan selector dropdown."""
    if not _route_plan_exists():
        return []
    plans = frappe.get_list("Route Plan",
        fields=["name", "title", "status", "effective_from", "effective_until", "is_default"],
        order_by="creation desc"
    )
    return plans


SHIPMENT_CARD_PREFIX = "TSHIP-"


def _shifts_served(shipment) -> list:
    """Every Operations Shift a card carries staff for.

    Most cards name one. An OLM stop shared by several roles finishing together lists
    them in ``aggregated_shifts`` and leaves ``operations_shift`` blank, because no
    single one of them is it - so reading only the Link field would see no shift on the
    cards that serve the most.
    """
    named = [s.strip() for s in (shipment.aggregated_shifts or "").split(",") if s.strip()]
    if shipment.operations_shift and shipment.operations_shift not in named:
        named.append(shipment.operations_shift)
    return named


def _inactive_shifts(shipments) -> set:
    """Which of the shifts these cards serve have been switched off."""
    names = set()
    for shipment in shipments:
        names.update(_shifts_served(shipment))
    if not names:
        return set()

    return {
        row.name
        for row in frappe.get_all(
            "Operations Shift",
            filters={"name": ["in", list(names)], "status": "Inactive"},
            fields=["name"],
        )
    }


def _serves_only_inactive_shifts(shipment, inactive_shifts) -> bool:
    """Is there nothing left on this card worth planning?

    Every shift it serves has to be inactive, not just one of them. An OLM card
    carrying three shifts still has to run for the two that are live, and hiding it
    because the third was switched off would take real demand off the board.

    A card that names no shift at all - an ad-hoc Trip Request journey - is never
    hidden: there is no shift to have been switched off.
    """
    served = _shifts_served(shipment)
    return bool(served) and all(name in inactive_shifts for name in served)


def _build_transportation_shipment_cards(fmt, to_utc, get_coords_cached, timedelta):
    """Return draggable cards for Transportation Shipment records.

    Each shipment renders as a single compact card (one per shipment) exposing
    the fields the pool template and placement logic consume: headcount, its
    routing-type badge, destination and a time window. Card ids are namespaced
    with ``TSHIP-`` so save_assignments can flip the shipment to Assigned when
    the card is dropped on a vehicle.

    Both Unassigned and Assigned shipments are returned: the frontend hides the
    Assigned ones from the pool via its ``assignedCards`` set, but keeps them in
    ``shipment_cards`` so placed blocks can still resolve their card (needed for
    trip chaining, block detail, and manifest building after a reload).
    """
    cards = []
    shipments = frappe.get_all(
        "Transportation Shipment",
        filters={"status": ["in", ["Unassigned", "Assigned"]]},
        fields=[
            "name",
            # Selected, not just filtered on: the driver-card guard below compares
            # against it, and an unselected field reads back as None.
            "status",
            "accommodation", "accommodation_name", "operations_shift",
            # Every shift the card serves, for the OLM stops one card covers several of.
            "aggregated_shifts",
            "operations_site", "stop_location", "headcount", "trip_direction",
            "routing_type_badge", "start_time", "end_time", "from_date", "to_date",
            "source_doctype", "source_docname", "pair_group",
            # What the card's own riders do, which its live direction stops saying once
            # the card is merged.
            "pre_merge_trip_direction",
            # Lineage for a card that was split off a bigger one.
            "is_split_overflow", "split_root",
            # Set by the generator on a placed card today's roster no longer produces.
            "needs_replan", "replan_reason",
        ],
    )
    if not shipments:
        return cards

    ship_names = [s.name for s in shipments]
    emp_rows = frappe.get_all(
        "Transportation Shipment Employee",
        filters={"parent": ["in", ship_names], "parenttype": "Transportation Shipment"},
        fields=["parent", "employee_id", "employee_name", "cell_number",
                "is_reliever", "relieving_employee", "relieving_employee_name",
                "absence_reason", "leave_from", "leave_to"],
        order_by="idx asc",
    )

    emps_by_ship = {}
    for row in emp_rows:
        emps_by_ship.setdefault(row.parent, []).append({
            "id": row.employee_id,
            "name": row.employee_name or row.employee_id,
            "mobile": row.cell_number or "",
            # Only the row flag marks a reliever: they are standing in for somebody on THIS
            # card today. The standing Rambo role on Employee does not count.
            "is_reliever": bool(row.is_reliever),
            # Only set when this rider is covering someone, and only for the day the card
            # was generated for - the drawer prints it as "Relieving X | ...".
            "relieving_employee": row.relieving_employee,
            "relieving_employee_name": row.relieving_employee_name,
            "absence_reason": row.absence_reason,
            "leave_from": str(row.leave_from) if row.leave_from else None,
            "leave_to": str(row.leave_to) if row.leave_to else None,
        })

    # WI-002306 AC2/AC3: a card whose riders are all drivers is not assignable demand -
    # nobody on it is travelling as a passenger. Generation stops making these, but
    # records made before that still exist, and an Assigned one cannot be pruned, so the
    # canvas has to refuse them itself rather than wait for a Generate run.
    drivers = driver_employees([row.employee_id for row in emp_rows])
    driver_only = {
        ship
        for ship, emps in emps_by_ship.items()
        if emps and all(e["id"] in drivers for e in emps)
    }
    # Only the ones nobody has planned yet. An Assigned card is sitting on a lane in a
    # saved plan, and a placed block resolves its card from this list - drop it and the
    # block loses its detail panel, its trip chain and its manifest row. Withdrawing a
    # card from the demand pool is this story's job; quietly emptying somebody's plan is
    # not.
    if driver_only:
        shipments = [
            s for s in shipments
            if s.name not in driver_only or s.status != "Unassigned"
        ]

    # a card for a shift that has been switched off is not work anybody is
    # going to plan. Generation already stops making them and prunes the Unassigned
    # ones, but that only runs daily or on the button - the dispatcher opening the board
    # in between would still be looking at them, and an Assigned card is never pruned.
    inactive_shifts = _inactive_shifts(shipments)
    shipments = [s for s in shipments if not _serves_only_inactive_shifts(s, inactive_shifts)]

    # An unplaced card the generator has emptied because every rider sits on one of its
    # own overflow cards is nothing to plan. A placed one stays, so its block keeps
    # resolving its card.
    split_roots = {s.split_root for s in shipments if s.split_root}
    shipments = [
        s for s in shipments
        if s.status != "Unassigned" or s.name not in split_roots or emps_by_ship.get(s.name)
    ]

    # Fallback times for shipments without an Operations Shift (ad-hoc journeys).
    trq_names = list({
        s.source_docname for s in shipments
        if s.source_doctype == "Trip Request" and s.source_docname
    })
    trq_time_map = {}
    if trq_names:
        for trq in frappe.get_all(
            "Trip Request",
            filters={"name": ["in", trq_names]},
            fields=["name", "departure_time", "return_time"],
        ):
            trq_time_map[trq.name] = trq

    # One batch for every place the cards below point at, so the loop reads coordinates
    # from the cache rather than querying per card.
    prime = getattr(get_coords_cached, "prime", None)
    if prime:
        prime(
            locations=[s.stop_location for s in shipments],
            accommodations=[s.accommodation for s in shipments],
        )

    for s in shipments:
        try:
            employees = emps_by_ship.get(s.name, [])

            trq = trq_time_map.get(s.source_docname) if s.source_docname else None
            # First time that was actually STATED, which is not the same as the first
            # truthy one: midnight is timedelta(0), so an `or` chain read a shift ending
            # at 00:00 as having no end and handed the card the 18:00 literal below
            #.
            dep = _stated_time(s.start_time, trq.departure_time if trq else None, "06:00:00")
            ret = _stated_time(s.end_time, trq.return_time if trq else None, "18:00:00")

            dep_utc = to_utc(str(dep))
            ret_utc = to_utc(str(ret))
            # A night shift ends earlier on the clock than it starts; only a shift with
            # no length recorded at all needs a fallback.
            if ret_utc == dep_utc:
                ret_utc = dep_utc + timedelta(hours=1)

            stop_coords = get_coords_cached("Location", s.stop_location) if s.stop_location else None
            acc_coords = get_coords_cached("Accommodation", s.accommodation) if s.accommodation else None

            direction = _normalize_direction(s.trip_direction)
            # A merged card is drawn and grouped as MIXED, but the canvas still has to
            # know whether its own riders board or alight to walk a merged run leg by
            # leg. The same rule the Route Plan save uses, so the seat count the
            # operator sees on the lane is the one the save will judge them by.
            own_direction = _card_direction(s.trip_direction, s.pre_merge_trip_direction)
            badge = (s.routing_type_badge or "DIRECT").upper()
            destination = s.stop_location or s.operations_site or ""

            cards.append({
                "id":                    f"{SHIPMENT_CARD_PREFIX}{s.name}",
                "shipment":              s.name,
                "is_shipment_doc":       True,
                "accommodation":         s.accommodation_name or s.accommodation or "—",
                "accommodation_coords":  {"lat": acc_coords[0], "lng": acc_coords[1]} if acc_coords else None,
                # Every generated card comes from an Operations Shift; a card serving
                # several names them all rather than claiming to be ad-hoc.
                "shift_name":            s.operations_shift or s.aggregated_shifts or "Ad-hoc",
                "site":                  s.operations_site or "",
                "site_location":         destination,
                "stop_location":         s.stop_location or "",
                "stop_coords":           {"lat": stop_coords[0], "lng": stop_coords[1]} if stop_coords else None,
                "headcount":             s.headcount or len(employees),
                "employees":             employees,
                "from_date":             str(s.from_date) if s.from_date else None,
                "to_date":               str(s.to_date) if s.to_date else None,
                "outbound_window_start": fmt(dep_utc - timedelta(minutes=PICKUP_BUFFER)),
                "outbound_window_end":   fmt(dep_utc),
                "return_window_start":   fmt(ret_utc),
                "return_window_end":     fmt(ret_utc + timedelta(minutes=PICKUP_BUFFER)),
                "shift_start":           fmt(dep_utc),
                "shift_end":             fmt(ret_utc),
                "type":                  badge,
                "direction":             direction,
                "own_direction":         own_direction,
                "pair_id":               f"{SHIPMENT_CARD_PREFIX}{s.pair_group}" if s.pair_group else f"{SHIPMENT_CARD_PREFIX}{s.name}",
                "shift_direction_label": "→ Outbound (To Site)" if direction == "OUTBOUND" else "← Return (From Site)",
                # AC 2.5: the pool marks a card that holds the staff who did not fit.
                "is_split_overflow": bool(s.is_split_overflow),
                "split_root": s.split_root or None,
                "needs_replan": bool(s.needs_replan),
                "replan_reason": s.replan_reason or "",
            })
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Transportation Shipment Card Build Error")
            continue

    return cards


def _shipment_from_card_id(card_id: str) -> str:
    """Extract the Transportation Shipment name from a namespaced card id.

    Returns an empty string for cards that are not backed by a shipment doc.
    """
    if not card_id or not card_id.startswith(SHIPMENT_CARD_PREFIX):
        return ""
    name = card_id[len(SHIPMENT_CARD_PREFIX):]
    for suffix in ("_OUTBOUND", "_RETURN", "_OUT", "_RET"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name


def _normalize_direction(value: str) -> str:
    """Collapse the direction vocabularies onto a single OUTBOUND/RETURN/MIXED flag.

    Shipment docs store ``trip_direction`` as "Outward"/"Return"/"Mixed"; the canvas
    swim items and Route Plan Assignment rows carry "OUTBOUND"/"RETURN"/"MIXED". Both
    map to the same flag so a companion match can validate direction across the
    vocabularies.

    MIXED is matched before the RETURN test rather than after it. The old
    two-way version answered "anything that is not a return is an outbound", so a
    merged card normalised to OUTBOUND: the canvas drew it orange instead of the merge
    colour, and the status sync compared a MIXED placement against an OUTBOUND
    shipment. A third direction has to be recognised, not defaulted.
    """
    flag = (value or "").strip().upper()
    if flag.startswith("MIX"):
        return "MIXED"
    return "RETURN" if flag.startswith("RET") else "OUTBOUND"


def _sync_shipment_statuses(items, previously_linked=None):
    """Reconcile Transportation Shipment status with the saved canvas state.

    Shipments placed on a vehicle become Assigned; shipments this plan carried
    before but no longer places revert to Unassigned. Uses db.set_value to
    update the status directly without re-running the shipment controller.

    A card is only counted as Assigned when the swim item's direction flag matches
    the shipment's own trip_direction. The outbound and return legs of one demand
    share a pair group (the trip_group hash), so this direction check keeps an
    outbound placement from ever flipping the paired return card to Assigned, and
    vice-versa — the two legs stay independently assignable to different vehicles
    (Multi-Day Lane Replication).
    """
    # Resolve each placed card to the direction(s) it was dropped in.
    placed_dirs_by_shipment = {}
    for item in items:
        name = _shipment_from_card_id(item.get("cardId", ""))
        if name:
            placed_dirs_by_shipment.setdefault(name, set()).add(
                _normalize_direction(item.get("direction", ""))
            )

    # Companion selection: a shipment is Assigned only when it exists AND the
    # direction it was placed in matches its own trip_direction (trip_group hash
    # AND direction flag — never one leg sweeping the other).
    assigned = set()
    if placed_dirs_by_shipment:
        shipment_dir = {
            row.name: _normalize_direction(row.trip_direction)
            for row in frappe.get_all(
                "Transportation Shipment",
                filters={"name": ["in", list(placed_dirs_by_shipment)]},
                fields=["name", "trip_direction"],
            )
        }
        mismatched = []
        for name, placed_dirs in placed_dirs_by_shipment.items():
            own_dir = shipment_dir.get(name)
            if own_dir is None:
                continue  # shipment vanished between save and sync
            if own_dir in placed_dirs:
                assigned.add(name)
            else:
                mismatched.append(
                    f"{name}: placed as {sorted(placed_dirs)}, shipment says {own_dir}"
                )

        if mismatched:
            # One entry per save: a stale browser disagrees about every card it carries.
            frappe.log_error(
                title="Transportation Shipment Direction Mismatch",
                message=(
                    "Left as they are - the plan still places these cards, so what needs "
                    "looking at is the direction flag, not the status:\n\n"
                    + "\n".join(mismatched)
                ),
            )

    for name in assigned:
        if frappe.db.get_value("Transportation Shipment", name, "status") != "Assigned":
            frappe.db.set_value("Transportation Shipment", name, "status", "Assigned")

    # Revert only shipments this plan dropped — never touch shipments that are
    # placed in a different Route Plan.
    from one_fm.one_fm.doctype.transportation_shipment.transportation_shipment import (
        unmerge_trip_shipment,
    )

    # A card the plan still places is never reverted, whatever its direction flag says:
    # `status` answers "is this shipment on a plan", and a mismatch is a flag to fix, not
    # a card to send back to the pool. Reverting one left it Unassigned with its block
    # still on the lane, and Generate Shipments deletes Unassigned shift-generated cards.
    still_placed = set(placed_dirs_by_shipment)

    for name in (previously_linked or set()):
        if not name or name in assigned or name in still_placed:
            continue
        # A cancelled card stays cancelled when its block leaves the lane.
        status = frappe.db.get_value("Transportation Shipment", name, "status")
        if status and status != "Inactive":
            frappe.db.set_value("Transportation Shipment", name, "status", "Unassigned")
            # A card returning to the pool takes its own direction back with it. Being
            # merged is a property of the block it was in, not of the journey the shipment
            # was generated for.
            unmerge_trip_shipment(name)

    # Cards still on the plan that have left a merged run are handled by
    # _unmerge_unmixed_placements, which runs before the rows are written - the row's
    # direction is read off the shipment, so it cannot wait until after the save.


def _link_shipment_on_manifest_rows(manifest_doc, v_rows, card_emp_map):
    """Set transportation_shipment on manifest detail rows for shipment blocks.

    Builds an employee -> shipment map from this vehicle's shipment-backed
    assignment rows and stamps it onto the matching manifest detail rows.
    Returns True if any row was changed. Only ever sets an extra reference
    field, so it never disturbs the reliever/attendance sync.
    """
    emp_to_ship = {}
    for row in v_rows:
        if not row.transportation_shipment:
            continue
        for emp in card_emp_map.get(row.card_id, []):
            emp_id = emp.get("id")
            if emp_id:
                emp_to_ship[emp_id] = row.transportation_shipment

    if not emp_to_ship:
        return False

    changed = False
    for detail in manifest_doc.transportation_manifest_details:
        shipment = emp_to_ship.get(detail.employee)
        if shipment and detail.transportation_shipment != shipment:
            detail.transportation_shipment = shipment
            changed = True
    return changed


def _shift_by_shipment(items) -> dict:
	"""{shipment: Operations Shift} read from the cards themselves.

	The row's ``shift`` is matched against Employee Schedule when relievers are attached,
	so it has to be a shift's name and nothing else. The browser sends the card's LABEL,
	which for an OLM stop serving several shifts names all of them - too long for the
	column and useless as a lookup. The document knows which shift it is, so ask it.
	"""
	names = {
		_shipment_from_card_id(item.get("cardId", "")) for item in (items or [])
	}
	names.discard(None)
	if not names:
		return {}

	return {
		doc.name: doc.operations_shift
		for doc in frappe.get_all(
			"Transportation Shipment",
			filters={"name": ["in", list(names)]},
			fields=["name", "operations_shift"],
		)
		if doc.operations_shift
	}


# How many times a write that lost a race is replayed before the conflict is handed
# to the operator. Two dispatchers saving into the same second is already the outer
# edge of what happens; three attempts is headroom, not a retry storm.
SAVE_CONFLICT_ATTEMPTS = 3


def retry_on_stale_timestamp(write, attempts: int = SAVE_CONFLICT_ATTEMPTS):
    """Replay ``write`` when another save committed to the same row first.

    A deadlock is replayed the same way: two saves locking vehicles in a different order
    is the same race, and MariaDB has already rolled the loser back.

    The canvas posts the WHOLE board on every action, and a manifest check-in re-reads
    its parent before touching one row - so a save that lost a race has nothing to
    merge: replaying it against the current document produces exactly the state the
    operator asked for. Frappe still refuses it. ``check_if_latest`` re-reads the row
    ``for update``, which blocks until the winning save commits and then reports a
    ``modified`` the loser never saw, raising TimestampMismatchError - the "Document
    has been modified after you have opened it" popup.

    On the board that landed twice: the popup, and a silent undo, because
    persistAssignments reloads the plan whenever a save fails and the reload put the
    card the dispatcher had just removed straight back onto the lane.

    Two details make the replay work:

    * The rollback is a FULL rollback, not a savepoint. MariaDB runs REPEATABLE READ
      here, so a savepoint would hand the retry the same stale snapshot it just failed
      on and it would fail again; ``rollback()`` opens a new transaction and with it a
      new snapshot. Anything the failed attempt wrote goes with it, which is the point -
      the retry redoes the whole operation from the current document.
    * ``msgprint`` QUEUES the popup text before raising, so the message outlives the
      exception. Without clearing it a retry that succeeds still delivers the error to
      the browser, which is the one thing AC1 asks us to stop doing.
    """
    for attempt in range(attempts):
        try:
            return write()
        except (frappe.TimestampMismatchError, frappe.QueryDeadlockError):
            if attempt == attempts - 1:
                # Out of attempts: let the message and the exception through, so a
                # genuinely contended document still tells the operator to reload
                # rather than failing silently.
                raise
            frappe.clear_last_message()
            frappe.db.rollback()


@frappe.whitelist()
def save_assignments(plan_name: str, swim_items: str, assigned_cards: str,
                     leg_timings: str = None, known_rows: str = None):
    """Save the board into the plan's Route Plan Assignment records.

    The board posts the whole canvas, but only what differs from the stored plan is
    written - see apply_plan_changes for how a canvas item is matched to its record and
    what counts as a change.

    ``leg_timings`` carries the minutes for the legs no card is filed against - the drive
    out of each accommodation - keyed by trip group and then by camp. They have no block
    on the lane to ride in on, so they are sent alongside the items and land on the camp
    rows _stamp_leg_details writes.

    ``known_rows`` is ``{card_id: modified}`` as the board last loaded or saved each card,
    so a card another planner changed since is refreshed rather than undone. A board
    that does not send it is trusted with every card, as before.
    """
    if not _route_plan_exists():
        frappe.throw(_("Route Plan DocType not found. Please run 'bench migrate' on this site first."))

    import json
    from one_fm.operations.doctype.route_plan.route_plan import apply_plan_changes

    legs = json.loads(leg_timings) if isinstance(leg_timings, str) else (leg_timings or {})
    known = json.loads(known_rows) if isinstance(known_rows, str) else known_rows

    # A replay starts from the posted board again: the save numbers its stops in place.
    return retry_on_stale_timestamp(
        lambda: apply_plan_changes(plan_name, json.loads(swim_items), legs, known)
    )


def card_row_values(item, directions, shifts) -> dict:
    """The Route Plan Assignment values a canvas item is stored as."""
    shipment = _shipment_from_card_id(item.get("cardId", ""))
    return frappe._dict({
        "card_id":                 item.get("cardId", ""),
        "transportation_shipment": shipment,
        "vehicle":                 item.get("vehicleId", ""),
        "direction":               _assignment_direction(item, directions.get(shipment)),
        "stop_index":              item.get("stopIndex", 0),
        "trip_group":              item.get("tripId", ""),
        "trip_name":               item.get("tripName", ""),
        "headcount":               item.get("headcount", 0),
        "start_time":              item.get("start", ""),
        "end_time":                item.get("end", ""),
        "site":                    item.get("_site", ""),
        # A shipment-backed row takes the shift off the document, and takes nothing
        # when the card serves several - the column means "the shift this row is
        # for", and a list of three is not an answer to that.
        "shift":                   (
            shifts.get(shipment, "") if shipment
            else str(item.get("_shift") or "")[:140]
        ),
        "accommodation":           item.get("_accommodation", ""),
        "stop_location":           item.get("_stopLocation", ""),
        "transit_minutes":         item.get("transitMinutes") or 0,
        "buffer_minutes":          item.get("bufferMinutes") or 0,
    })


# The columns load_assignments reads; the rest of a row is never sent to the board.
LOAD_FIELDS = [
    "name", "card_id", "vehicle", "direction", "start_time", "end_time", "headcount",
    "trip_group", "trip_name", "stop_index", "transit_minutes", "buffer_minutes", "site",
    "shift", "accommodation", "stop_location", "transportation_shipment", "is_camp_leg",
    "is_home_leg", "origin_location", "qoa_time", "modified",
]


@frappe.whitelist()
def load_assignments(plan_name: str = ""):
    """Load saved route planner swim items from a Route Plan.
    If plan_name is empty, loads the currently Active plan.
    """
    if not _route_plan_exists():
        return {"status": "empty", "message": _("Route Plan DocType not migrated yet.")}

    if not plan_name:
        # Prioritize the plan marked as default; fall back to Active if no default
        plan_name = frappe.db.get_value("Route Plan", {"is_default": 1}, "name")
        if not plan_name:
            plan_name = frappe.db.get_value("Route Plan", {"status": "Active"}, "name")

    if not plan_name:
        return {"status": "empty"}

    plan = frappe.db.get_value(
        "Route Plan", plan_name,
        ["name", "title", "status", "effective_from", "effective_until", "is_default",
         "last_modified_by_user", "last_modified_at"],
        as_dict=True,
    )
    if not plan:
        frappe.throw(_("Route Plan {0} not found").format(plan_name), frappe.DoesNotExistError)
    frappe.has_permission("Route Plan", "read", plan_name, throw=True)

    swim_items, leg_timings, assigned_card_ids = plan_payload(
        get_plan_rows(plan_name, fields=LOAD_FIELDS)
    )

    return {
        "status": "ok",
        "leg_timings": leg_timings,
        "plan_name": plan.name,
        "plan_title": plan.title,
        "plan_status": plan.status,
        "effective_from": str(plan.effective_from) if plan.effective_from else None,
        "effective_until": str(plan.effective_until) if plan.effective_until else None,
        "is_default": plan.is_default,
        "swim_items": swim_items,
        "assigned_cards": list(assigned_card_ids),
        "saved_by": plan.last_modified_by_user,
        "saved_at": str(plan.last_modified_at) if plan.last_modified_at else None
    }


def fold_leg_timings(rows) -> dict:
    """The camp and home legs of ``rows``, keyed by run and camp, as the board holds them.

    The minutes of the legs no card is filed against. Without them a re-opened Trip
    Builder showed the camp leg back on a default nobody typed, and every stop after it
    moved with it.
    """
    leg_timings = {}
    for row in rows:
        if not cint(row.is_camp_leg):
            continue
        held = leg_timings.setdefault(
            row.trip_group or camp_leg_group(row.card_id),
            {"departure": None, "arrival": None, "home": None, "qoa_time": None,
             "camps": {}},
        )
        place = row.origin_location or row.stop_location
        minutes = {
            "transit_minutes": row.transit_minutes or 0,
            "buffer_minutes": row.buffer_minutes or 0,
        }
        if cint(row.is_home_leg):
            # When the run is over, which is the drive back rather than the last drop.
            held["arrival"] = row.end_time
            held["home"] = dict(minutes, place=place)
        else:
            # The moment the bus leaves, which no block can be read for: the first
            # block is the first SITE, reached after the camp leg.
            held["departure"] = held["departure"] or row.start_time
            held["qoa_time"] = held["qoa_time"] or (
                str(row.qoa_time) if row.qoa_time else None
            )
            if place:
                held["camps"][place] = minutes
    return leg_timings


def plan_payload(rows):
    """``(swim_items, leg_timings, assigned card ids)`` for stored rows, as the board reads them."""
    # A saved row's ``headcount`` is a snapshot of the moment the card was dropped and
    # is never refreshed, so a shipment that has since gained or lost an employee left
    # the timeline block and the client-side seat guard reading a number the sidebar
    # (which loads the shipment) already disagreed with. The shipment is the authority
    # here for the same reason it is on the Route Plan save.
    live = live_headcounts(rows)

    # What the shipments this plan places are called, for rows whose own copies were
    # blanked by an older save. One query rather than one per row.
    shipment_meta = {
        row.name: {
            "site": row.operations_site or "",
            "shift": row.operations_shift or row.aggregated_shifts or "",
            "accommodation": row.accommodation_name or row.accommodation or "",
            "stop_location": row.stop_location or "",
        }
        for row in frappe.get_all(
            "Transportation Shipment",
            filters={"name": ["in", list({
                r.transportation_shipment for r in rows
                if r.transportation_shipment
            })] or [""]},
            fields=["name", "operations_site", "operations_shift", "aggregated_shifts",
                    "accommodation", "accommodation_name", "stop_location"],
        )
    }

    swim_items = []
    assigned_card_ids = set()
    leg_timings = fold_leg_timings(rows)

    for row in rows:
        if cint(row.is_camp_leg):
            continue

        # A placed card is Assigned and so is not a pool card, and older saves
        # overwrote a row's saved names with empty strings once that happened - which
        # left the detail drawer unable to build a card for the block, so clicking it
        # did nothing at all. The shipment the row points at still knows them, so a
        # blank copy is filled in from there rather than left dead.
        held = shipment_meta.get(row.transportation_shipment) or {}

        swim_items.append({
            "id":        f"{row.card_id}_{row.direction}_{row.name}",
            "cardId":    row.card_id,
            "vehicleId": row.vehicle,
            "direction": row.direction,
            "start":     row.start_time,
            "end":       row.end_time,
            "headcount": row_headcount(row, live),
            "conflict":  False,
            "tripId":    row.trip_group or None,
            "tripName":  row.trip_name or None,
            "stopIndex": row.stop_index or 0,
            "totalStops": 0,  # recalculated client-side
            # Per-leg minutes as typed in the Merge Trip modal. Round-tripped rather
            # than re-derived from the timestamps: the block position is a rendering of
            # these numbers, and reading it backwards loses the operator's intent
            # (a 0-minute buffer and a 0-minute gap are not the same statement).
            "transitMinutes": row.transit_minutes or 0,
            "bufferMinutes": row.buffer_minutes or 0,
            # Saved metadata for detail panel fallback
            "_site":          row.site or held.get("site") or "",
            "_shift":         row.shift or held.get("shift") or "",
            "_accommodation": row.accommodation or held.get("accommodation") or "",
            "_stopLocation":  row.stop_location or held.get("stop_location") or "",
            # What the board last saw of this record, so a later save can tell a card
            # another planner has changed since.
            "rowModified": str(row.modified),
        })
        assigned_card_ids.add(row.card_id)

    # Recalculate totalStops per trip group
    trip_counts = {}
    for item in swim_items:
        if item["tripId"]:
            trip_counts[item["tripId"]] = trip_counts.get(item["tripId"], 0) + 1
    for item in swim_items:
        if item["tripId"] and item["tripId"] in trip_counts:
            item["totalStops"] = trip_counts[item["tripId"]]

    return swim_items, leg_timings, assigned_card_ids


def _clock_seconds(stamp):
	"""Seconds past midnight of an assignment stamp, or None.

	The DATE half of these stamps is the multi-day lock's lifespan, not the day the bus
	runs (TR-8), so every comparison between two of them has to be made on the time of
	day alone. The same mistake was fixed on the manifest page; this is its
	server-side twin.
	"""
	if not stamp:
		return None
	try:
		at = get_datetime(stamp)
	except Exception:
		return None
	if at is None:
		return None
	return at.hour * 3600 + at.minute * 60 + at.second


def _earliest_by_clock(stamps):
	"""The stamp whose CLOCK time is earliest, returned unchanged."""
	dated = [(sec, s) for s in stamps if (sec := _clock_seconds(s)) is not None]
	return min(dated)[1] if dated else ""


def _latest_by_clock(stamps):
	"""The stamp whose CLOCK time is latest, returned unchanged."""
	dated = [(sec, s) for s in stamps if (sec := _clock_seconds(s)) is not None]
	return max(dated)[1] if dated else ""


def _clock_gap(start, end) -> int:
	"""Seconds from one stamp to another, by time of day, wrapping at midnight."""
	a, b = _clock_seconds(start), _clock_seconds(end)
	if a is None or b is None:
		return 0
	gap = b - a
	return gap + 86400 if gap < 0 else gap


def visit_times(row_start, row_end, own_direction, camp_departure=None) -> tuple:
	"""When the bus is where each half of a card happens: (boards, alights).

	A row runs from the moment the bus is AT its stop to the moment it reaches the next
	one. So an outward card's riders are set down at its START - reading the end put
	every drop-off one leg late on the driver's page, and made the run's first stop an
	hour after it had left. They board back at the camp, which is earlier than any card
	row and is why the camp leg has to be read for it.

	A return card is the other way round: collected at its stop, carried to the camp.
	"""
	if own_direction == "RETURN":
		return row_start, row_end
	return (camp_departure or row_start), row_start


def manifest_row_order(rows) -> list:
	"""A vehicle's rows in the order the bus drives them.

	The trips of a vehicle by when each one leaves, and the stops of a trip by their
	place in it. Sorted by the trip group HASH before this, so a 06:48 run could be
	listed after an 08:27 one - and the vehicle's day then read 08:27 to 07:12, wrapping
	midnight into a 22h 45m shift.
	"""
	def run_of(row):
		return row.trip_group or f"\0{row.card_id}"

	def clock_of(row):
		at = _canvas_clock(row.start_time)
		return _NO_CLOCK if at is None else at

	# By the hour each run leaves in Kuwait, counted from where the canvas starts its
	# day. The raw stamp cannot be used: its DATE half is the multi-day lock lifespan
	# (TR-8), not the day the bus runs, so a run placed on 09-10 sorted after one
	# placed on 08-20 however much earlier it left.
	leaves = {}
	for row in rows:
		at = clock_of(row)
		key = run_of(row)
		if key not in leaves or at < leaves[key]:
			leaves[key] = at

	def into_run(row):
		at, left = clock_of(row), leaves[run_of(row)]
		if at == _NO_CLOCK:
			return 0 if left == _NO_CLOCK else _DAY
		return (at - left) % _DAY

	# Within a run, by how long after it left the bus is at each stop. stop_index is
	# the order the cards were dropped on the lane, which a re-timed run can leave out
	# of step with itself, so it only breaks ties. The run key keeps two runs that leave
	# at the same minute from interleaving their stops.
	return sorted(rows, key=lambda row: (
		leaves[run_of(row)], run_of(row), into_run(row), cint(row.stop_index)
	))


_DAY = 24 * 60 * 60
# Stamps are UTC ("...Z"); the site runs on Asia/Kuwait, UTC+3, and the canvas starts
# its day three hours before local midnight (get_route_planner_data's global_start).
_KUWAIT_OFFSET = 3 * 60 * 60
_CANVAS_LEAD = 3 * 60 * 60
_NO_CLOCK = _DAY


def _canvas_clock(stamp):
	"""Seconds from the canvas's day start to when this stamp's TIME OF DAY falls in Kuwait.

	None when the stamp has no readable time. Zero is a real answer (the canvas's first
	second), so callers must compare with ``is None`` and never ``or`` it away.
	"""
	seconds = _iso_time_of_day(stamp)
	if seconds is None:
		return None
	return (seconds + _KUWAIT_OFFSET + _CANVAS_LEAD) % _DAY


def _run_departures(rows, legs) -> dict:
	"""``{run key: stamp}`` of the earliest departure of each run, by canvas clock.

	The camp leg is when the bus actually leaves, which is before any card's own row, so
	the legs count too (a home leg is the way back and never a departure).
	"""
	best = {}

	def consider(key, stamp):
		at = _canvas_clock(stamp)
		if at is not None and (key not in best or at < best[key][0]):
			best[key] = (at, stamp)

	for row in rows:
		consider(row.trip_group or f"\0{row.card_id}", row.start_time)
	for leg in legs:
		if leg.trip_group and not cint(leg.is_home_leg):
			consider(leg.trip_group, leg.start_time)
	return {key: stamp for key, (_at, stamp) in best.items()}


def _rebase_stamp(stamp, departure):
	"""``stamp`` moved onto the day its run departs, rolled forward past midnight.

	Only the time of day of a stamp is meaningful (its date is the lock lifespan), so
	the manifest page cannot sort stops on the raw stamps. Putting every visit of a run
	on the departure's own day makes them sortable as they are; a visit that falls
	earlier on the clock than the departure is after midnight and lands on the next day.
	"""
	if not stamp or not departure:
		return stamp
	at, left = _canvas_clock(stamp), _canvas_clock(departure)
	if at is None or left is None:
		return stamp
	try:
		from datetime import timedelta

		base = get_datetime(str(departure).replace("T", " ").replace("Z", "").strip())
		return (base + timedelta(seconds=(at - left) % _DAY)).strftime("%Y-%m-%dT%H:%M:%SZ")
	except Exception:
		return stamp


def _index_manifest_rows(rows) -> tuple:
	"""Manifest detail rows keyed by (employee, stop_id, trip_id, action) and by
	(employee, stop_name, trip_id, action), every row kept in row order."""
	primary, by_stop_name = {}, {}
	for r in rows:
		primary.setdefault(
			(r.employee, r.stop_id or "", r.trip_id or "", r.employee_action), []
		).append(r)
		by_stop_name.setdefault(
			(r.employee, r.stop_name or "", r.trip_id or "", r.employee_action), []
		).append(r)
	return primary, by_stop_name


def _claim_manifest_row(indexes, employee, stop_location, trip_id, is_return, claimed: set):
	"""The manifest row for one appearance of ``employee``, or None.

	Matches on stop_id, then on stop_name for rows made before stop_id existed, always on
	the same trip and action. There is no employee-only fallback, so a row from another
	trip never lends its attendance or replacement. A row is handed out once (``claimed``).
	"""
	primary, by_stop_name = indexes
	action = "Dropping Off" if is_return else "Boarding"
	direction = "RETURN" if is_return else "OUTBOUND"
	stop_location = stop_location or ""
	keys = (
		(primary, (employee, f"{stop_location}|{direction}", trip_id or "", action)),
		(by_stop_name, (employee, stop_location, trip_id or "", action)),
	)
	for index, key in keys:
		for r in index.get(key, ()):
			if id(r) not in claimed:
				claimed.add(id(r))
				return r
	return None


def _save_labels_only(manifest_doc) -> None:
	"""Store refreshed Day Off / Leave labels; a failure is logged, never raised."""
	savepoint = "manifest_labels_" + frappe.generate_hash(length=8)
	frappe.db.savepoint(savepoint)
	# A refused save puts its message on the response; only that message is taken back.
	messages_before = len(frappe.local.message_log or [])
	try:
		manifest_doc.save()
	except Exception as e:
		# is_deadlocked reads e.args[0]; an error raised bare (frappe.PermissionError is,
		# in places) has none, and must not turn a refused save into a broken page.
		if e.args and frappe.db.is_deadlocked(e):
			# A deadlock rolls back the whole transaction, savepoint included, which also
			# undoes the manifests this request already inserted or saved. Carrying on would
			# hand the page rows that no longer exist; fail the request, as it did before.
			raise
		frappe.db.rollback(save_point=savepoint)
		manifest_doc.flags.pop("off_duty_stamped", None)
		frappe.logger("transportation_manifest").warning(
			f"Off-duty labels not stored on {manifest_doc.name}: {frappe.get_traceback()}"
		)
		if frappe.local.message_log:
			del frappe.local.message_log[messages_before:]


@frappe.whitelist()
def get_manifest_data_for_plan(plan_name: str, vehicles: str | None = None):
	"""Build manifest ROUTE_DATA from a saved Route Plan.

	``vehicles`` (JSON list) narrows the build to those vehicles, so the page can draw
	one departure slot before the whole day has loaded.

	This is the server-side equivalent of the client-side buildManifestData().
	It reconstructs the manifest JSON from the plan's saved assignments and
	live employee/vehicle/shift data so that the Transportation Manifest page
	can render without depending on in-memory state.
	"""
	if not _route_plan_exists():
		frappe.throw(_("Route Plan DocType not found. Please run 'bench migrate' on this site first."))

	doc = frappe.db.get_value("Route Plan", plan_name, ["name", "title"], as_dict=True)
	if not doc:
		frappe.throw(_("Route Plan {0} not found").format(plan_name), frappe.DoesNotExistError)
	frappe.has_permission("Route Plan", "read", plan_name, throw=True)
	# In the order the plan lists them (idx, then creation): the rows of each vehicle
	# keep the trip order they were saved in.
	vehicles = frappe.parse_json(vehicles) if vehicles else None
	assignments = get_plan_rows(plan_name, vehicles=vehicles)

	# A camp leg describes a stop the bus makes; no card is filed against it and it
	# carries no roster, so the manifest is compiled from the rows that stand for one.
	rows = card_rows(assignments)
	# The camp and home legs, kept aside: they carry no roster and are never stops on
	# the manifest, but they are when the bus actually leaves and when it gets back.
	leg_rows = {}
	camp_departure = {}
	for row in assignments:
		if cint(row.is_camp_leg) and row.vehicle:
			leg_rows.setdefault(row.vehicle, []).append(row)
			if not cint(row.is_home_leg) and row.trip_group and row.start_time:
				# Per camp, not per run: a bus that loads at two camps leaves the second
				# when it gets there. Keyed by the run alone, both camps printed the same
				# departure on the driver's page.
				place = row.origin_location or row.stop_location
				camp_departure[(row.trip_group, place)] = row.start_time
				held = camp_departure.get(row.trip_group)
				camp_departure[row.trip_group] = min(held, row.start_time) if held else row.start_time
	if not rows:
		return {"status": "empty", "message": _("This plan has no assignments.")}

	slug = lambda s: (s or "").replace(" ", "-").replace("_", "-")

	# ── Collect unique references from assignments ──
	vehicle_ids = list({row.vehicle for row in rows if row.vehicle})
	shift_names = list({row.shift for row in rows if row.shift})

	# ── Batch-fetch vehicle metadata ──
	vehicle_map = {}
	if vehicle_ids:
		for v in frappe.get_all("Vehicle",
			filters={"name": ["in", vehicle_ids]},
			fields=["name", "license_plate", "location", "seats", "custom_max_passenger_capacity",
					"one_fm_vehicle_type", "make", "model", "employee"]
		):
			vehicle_map[v.name] = v

	# Batch-fetch accommodation labels for vehicle locations
	veh_locations = list({v.location for v in vehicle_map.values() if v.location})
	veh_acc_map = {}
	if veh_locations:
		for row in frappe.get_all("Accommodation",
			filters={"transport_stop_location": ["in", veh_locations]},
			fields=["transport_stop_location", "accommodation"]
		):
			veh_acc_map[row.transport_stop_location] = row.accommodation

	MAHBOULA_LABELS = {"Mahboula 3", "Mahboula 12", "Mahboula 13", "Mahboula 15"}

	# ── Batch-fetch shift docs ──
	shift_doc_map = {}
	if shift_names:
		for s in frappe.get_all("Operations Shift",
			filters={"name": ["in", shift_names]},
			fields=["name", "site", "start_time", "end_time"]
		):
			shift_doc_map[s.name] = s

	# ── Batch-fetch site locations ──
	all_sites = list({s.site for s in shift_doc_map.values() if s.site})
	site_location_map = {}
	if all_sites:
		for row in frappe.get_all("Operations Site",
			filters={"name": ["in", all_sites]},
			fields=["name", "site_location"]
		):
			site_location_map[row.name] = row.site_location or row.name

	# ── Fetch shipment cards for employee data ──
	# Each card's riders are read from its shipment below, not from a rebuild of the
	# whole schedule board.
	card_emp_map = {}
	card_headcount_map = {}

	shipment_by_card = {
		row.card_id: row.transportation_shipment
		for row in rows
		if row.transportation_shipment
	}
	if shipment_by_card:
		ship_names = list({v for v in shipment_by_card.values() if v})
		emps_by_ship = {}
		for r in frappe.get_all(
			"Transportation Shipment Employee",
			filters={"parent": ["in", ship_names], "parenttype": "Transportation Shipment"},
			fields=["parent", "employee_id", "employee_name", "cell_number",
					"is_reliever", "relieving_employee_name", "absence_reason",
					"leave_from", "leave_to"],
			order_by="idx asc",
		):
			emps_by_ship.setdefault(r.parent, []).append(
				{
					"id": r.employee_id,
					"name": r.employee_name or r.employee_id,
					"mobile": r.cell_number or "",
					# The cover details of THIS appearance, stamped on its own row, so a
					# rider on two trips never shows one trip's cover on the other.
					"is_reliever": bool(r.is_reliever),
					"relieving_employee_name": r.relieving_employee_name,
					"absence_reason": r.absence_reason,
					"leave_from": str(r.leave_from) if r.leave_from else None,
					"leave_to": str(r.leave_to) if r.leave_to else None,
				}
			)
		for card_id, ship_name in shipment_by_card.items():
			emps = emps_by_ship.get(ship_name, [])
			card_emp_map[card_id] = emps
			card_headcount_map[card_id] = len(emps)

	# ── Build manifest data structure ──
	shipments = []
	vehicles_list = []
	routes = []
	ship_emp = {}
	ship_return_emp = {}
	ship_site = {}
	ship_shift = {}
	v_meta = {}
	c_map = {}  # dirKey -> { lbl, idx }
	si = 0

	# Lazily sync Transportation Manifest documents for each vehicle on today's date
	schedule_date_str = frappe.utils.today()
	# Sorted, so two people opening the page take the manifests' row locks in the same
	# order rather than in whatever order a set happens to iterate in each worker.
	assigned_vehicles = sorted({row.vehicle for row in rows if row.vehicle})
	
	manifests = {}

	# One query for every vehicle's manifest of the day instead of one per vehicle. The
	# newest wins, as the single-row lookup it replaces did.
	manifest_name_by_vehicle = {}
	_vehicles_with_id = [v for v in assigned_vehicles if v]
	if _vehicles_with_id:
		for _m in frappe.get_all(
			"Transportation Manifest",
			filters={"vehicle_no": ["in", _vehicles_with_id], "schedule_date": schedule_date_str},
			fields=["name", "vehicle_no"],
			order_by="creation desc",
		):
			manifest_name_by_vehicle.setdefault(_m.vehicle_no, _m.name)

	# Day Off / Leave labels, read once for every rider on every card. The morning ride
	# home from a night shift is judged on the day the shift started (see
	# overnight_return_cards). Riders only some manifests carry (a Rambo reliever the
	# compiler added) are looked up as each manifest is stamped, and added to the map.
	_checked_cards = {s for s in shipment_by_card.values() if s}
	overnight_returns = overnight_return_cards(_checked_cards)
	_today = frappe.utils.getdate(schedule_date_str)
	_yesterday = frappe.utils.add_days(_today, -1)
	off_duty_known = off_duty_lookup({
		(emp.get("id"), _yesterday if shipment_by_card.get(card_id) in overnight_returns else _today)
		for card_id, emps in card_emp_map.items()
		for emp in emps
		if emp.get("id")
	})

	for v_id in assigned_vehicles:
		manifest_name = manifest_name_by_vehicle.get(v_id)
		if manifest_name:
			manifest_doc = frappe.get_doc("Transportation Manifest", manifest_name)
		else:
			if not frappe.has_permission("Transportation Manifest", "create"):
				continue
			manifest_doc = frappe.new_doc("Transportation Manifest")
			manifest_doc.vehicle_no = v_id
			manifest_doc.schedule_date = schedule_date_str

		# Always sync rows — handles both new and existing manifests
		v_rows = [row for row in rows if row.vehicle == v_id]
		run_departure = _run_departures(v_rows, leg_rows.get(v_id, []))

		# trip_time: when the bus leaves this row's camp, else when its run leaves.
		def departure_of(a_row, run_departure=run_departure):
			stamp = (
				camp_departure.get((a_row.trip_group, a_row.origin_location))
				or camp_departure.get(a_row.trip_group)
				or run_departure.get(a_row.trip_group or f"\0{a_row.card_id}")
			)
			clock = _time_field(_local_seconds(stamp))
			return clock[:5] if clock else None

		rows_changed = sync_manifest_details(manifest_doc, v_rows, card_emp_map, departure_of=departure_of)

		# The manifest header inherits the run's direction and, for a merged run, its
		# shared group key. Read from the assignment rows rather than passed
		# in, because those rows are what the vehicle is actually scheduled to do today.
		if _inherit_trip_identity(manifest_doc, v_rows):
			rows_changed = True

		# Stamp the source shipment onto the compiled manifest detail rows so the
		# vehicle's manifest array references the Transportation Shipment record.
		if _link_shipment_on_manifest_rows(manifest_doc, v_rows, card_emp_map):
			rows_changed = True

		# Recompute per-camp stop numbering in memory so existing manifests pick up
		# the current sequencing rule (per unique camp, incl. Direct) even when their
		# rows are otherwise unchanged — the manifest page's per-camp banners + lock
		# depend on it (MA2-11). Persist if the numbers actually shifted.
		_old_seqs = [(r.name, r.stop_sequence) for r in manifest_doc.transportation_manifest_details]
		manifest_doc.populate_stop_sequence_and_pickup_accommodation()
		if _old_seqs != [(r.name, r.stop_sequence) for r in manifest_doc.transportation_manifest_details]:
			rows_changed = True

		# Re-read on every build, so a roster or leave change made during the day shows the
		# next time the page is opened (HD 1990277).
		# A row kept from an earlier build may stand on a card the plan no longer carries;
		# judge its ride on the same day validate would, or the label flips each open.
		_unseen = {
			r.transportation_shipment for r in manifest_doc.transportation_manifest_details
			if r.transportation_shipment and r.transportation_shipment not in _checked_cards
		}
		if _unseen:
			overnight_returns |= overnight_return_cards(_unseen)
			_checked_cards |= _unseen
		labels_changed = manifest_doc.stamp_off_duty_status(off_duty_known, overnight_returns)
		manifest_doc.flags.off_duty_stamped = True

		if manifest_doc.is_new():
			manifest_doc.insert()
		elif rows_changed:
			manifest_doc.check_permission("write")
			manifest_doc.save()
		elif labels_changed and manifest_doc.has_permission("write"):
			# A label is the only change. It is shown from the copy built here either way,
			# so storing it is best effort: a manifest that cannot be saved right now (a
			# driver's check-in saved it a moment ago, or an older row no longer validates)
			# must not stop the page from opening, which it never did before labels.
			_save_labels_only(manifest_doc)
		manifest_doc.flags.pop("off_duty_stamped", None)

		manifests[v_id] = manifest_doc

	# Trip header driver: the manifest's driver, else the vehicle's.
	driver_of = {
		vid: (m.driver_name if m else None) or (vehicle_map.get(vid) or {}).get("employee")
		for vid, m in ((vid, manifests.get(vid)) for vid in vehicle_ids)
	}
	driver_map = {}
	if any(driver_of.values()):
		for row in frappe.get_all("Employee",
			filters={"name": ["in", list({d for d in driver_of.values() if d})]},
			fields=["name", "employee_name", "cell_number"]
		):
			driver_map[row.name] = row

	# Resolve Accommodation display labels once (collapsing Mahboula sub-camps),
	# so the manifest page can group boarding staff camp-by-camp (MA2-11).
	acc_label_cache = {}

	# Everything the enrichment below would otherwise look up row by row: the camp
	# label of each pickup accommodation and the name/mobile of each reliever, one
	# query each for the whole manifest set.
	_detail_rows = [
		d for m in manifests.values() for d in m.transportation_manifest_details
	]
	acc_name_map = {}
	_acc_ids = list({d.pickup_accommodation for d in _detail_rows if d.pickup_accommodation})
	if _acc_ids:
		for _a in frappe.get_all(
			"Accommodation", filters={"name": ["in", _acc_ids]}, fields=["name", "accommodation"]
		):
			acc_name_map[_a.name] = _a.accommodation
	reliever_info = {}
	_reliever_ids = list({d.reliever_employee for d in _detail_rows if d.reliever_employee})
	if _reliever_ids:
		for _e in frappe.get_all(
			"Employee", filters={"name": ["in", _reliever_ids]},
			fields=["name", "employee_name", "cell_number"],
		):
			reliever_info[_e.name] = _e

	# Per manifest, built once. Rows handed out are remembered so two appearances under
	# one key get two rows (see _claim_manifest_row).
	_row_index_cache = {}
	_claimed_rows = set()

	def _row_indexes(vehicle_id, manifest_doc):
		if vehicle_id not in _row_index_cache:
			_row_index_cache[vehicle_id] = _index_manifest_rows(
				manifest_doc.transportation_manifest_details
			)
		return _row_index_cache[vehicle_id]

	def _acc_label(acc):
		if not acc:
			return None
		if acc not in acc_label_cache:
			lbl = acc_name_map.get(acc) or acc
			acc_label_cache[acc] = "Mahboula Camp" if lbl in MAHBOULA_LABELS else lbl
		return acc_label_cache[acc]

	def enrich_employees(emp_list, vehicle_id, stop_location, trip_id, is_return):
		manifest_doc = manifests.get(vehicle_id)
		if not manifest_doc:
			return emp_list
			
		enriched = []
		indexes = _row_indexes(vehicle_id, manifest_doc)

		for emp in emp_list:
			matching_row = _claim_manifest_row(
				indexes, emp.get("id"), stop_location, trip_id, is_return, _claimed_rows
			)

			emp_copy = dict(emp)
			# Manifest link is stamped regardless of match so the page can wire the
			# per-camp attendance-check trigger/lock to the right manifest (MA2-11).
			emp_copy["manifest"] = manifest_doc.name if not manifest_doc.is_new() else None
			if matching_row:
				emp_copy["row_id"] = matching_row.name
				emp_copy["attendance_status"] = matching_row.attendance_status
				# "Day Off" or "Leave": shown as a label, not checked in, not counted.
				emp_copy["off_duty_status"] = matching_row.off_duty_status or ""
				emp_copy["qoa_status"] = matching_row.qoa_status
				emp_copy["qoa_reason"] = matching_row.qoa_reason
				emp_copy["requires_reliever"] = matching_row.requires_reliever
				emp_copy["reliever_employee"] = matching_row.reliever_employee
				# Pickup camp + stop sequence drive the DEPART camp banners and the
				# strictly-sequential unlock (MA2-11).
				emp_copy["pickup_accommodation"] = matching_row.pickup_accommodation
				emp_copy["pickup_camp_label"] = _acc_label(matching_row.pickup_accommodation)
				emp_copy["stop_sequence"] = matching_row.stop_sequence or 1
				emp_copy["trip_time"] = matching_row.trip_time
				emp_copy["employee_action"] = matching_row.employee_action
				emp_copy["operations_shift"] = matching_row.operations_shift
				emp_copy["operations_site"] = matching_row.operations_site
				emp_copy["operations_role"] = matching_row.operations_role
				emp_copy["project"] = matching_row.project
				emp_copy["start_time"] = str(matching_row.start_time) if matching_row.start_time else None
				emp_copy["end_time"] = str(matching_row.end_time) if matching_row.end_time else None
				
				if matching_row.reliever_employee:
					_rel = reliever_info.get(matching_row.reliever_employee) or {}
					rel_name = _rel.get("employee_name") or matching_row.reliever_employee
					rel_mobile = _rel.get("cell_number") or ""
					emp_copy["replacement"] = {
						"id": matching_row.reliever_employee,
						"name": rel_name,
						"mobile": rel_mobile
					}
			else:
				emp_copy["row_id"] = ""
				
			enriched.append(emp_copy)
		return enriched

	# Which way each card's own riders travel. A merged card is labelled MIXED, so the
	# label can no longer say whether its riders board at the stop or leave there - and
	# the manifest page decides drop-off vs pick-up from exactly that.
	ship_own_dir = {}
	_own_dir_by_shipment = {}
	_ship_names = [r.transportation_shipment for r in rows if r.transportation_shipment]
	if _ship_names:
		for _r in frappe.get_all(
			"Transportation Shipment",
			filters={"name": ["in", list(set(_ship_names))]},
			fields=["name", "trip_direction", "pre_merge_trip_direction"],
		):
			_own_dir_by_shipment[_r.name] = _card_direction(
				_r.trip_direction, _r.pre_merge_trip_direction
			)

	# Process assignments to build shipments
	for row in rows:
		dir_key = f"{row.card_id}_{row.direction}"
		if dir_key in c_map:
			continue  # Already created shipment for this card+direction

		lbl = f"{slug(row.accommodation)}_{si}_{slug(row.stop_location)}_{row.direction}"
		idx = si
		si += 1

		shipments.append({"label": lbl, "pickups": [{}], "deliveries": [{}]})

		# The card's own riders, whichever way this leg travels. A return leg used to
		# read a separate `return_employees` list, which nothing has ever filled - so
		# every return row on the driver's manifest listed NOBODY while its card
		# carried the people. A card's riders go out and come back; the
		# leg only says which way they are travelling.
		emps = card_emp_map.get(row.card_id, [])
		boards = row.direction == "RETURN"
		ship_emp[lbl] = (
			enrich_employees(emps, row.vehicle, row.stop_location or "", row.trip_group, boards)
			if emps else []
		)
		ship_return_emp[lbl] = ship_emp[lbl] if boards else []

		# Site location
		if row.shift and row.shift in shift_doc_map:
			shift_site = shift_doc_map[row.shift].site
			ship_site[lbl] = site_location_map.get(shift_site, row.stop_location or "")
		else:
			ship_site[lbl] = row.stop_location or ""

		ship_shift[lbl] = row.shift or ""
		ship_own_dir[lbl] = _own_dir_by_shipment.get(
			row.transportation_shipment
		) or _normalize_direction(row.direction)
		c_map[dir_key] = {"lbl": lbl, "idx": idx}

	# ── Build vehicles and routes ──
	# Group assignments by vehicle, preserving trip order
	vehicle_order = []
	vehicle_items = {}  # vehicle_id -> [rows]
	for row in rows:
		if row.vehicle not in vehicle_items:
			vehicle_items[row.vehicle] = []
			vehicle_order.append(row.vehicle)
		vehicle_items[row.vehicle].append(row)

	# The manifest's tabs follow the SCHEDULE's vehicle order. Built from
	# the assignment rows alone this was first-appearance order - whatever order the
	# canvas happened to save its rows in - so the same fleet was listed one way on the
	# board and another on the driver's page, and a supervisor comparing the two had to
	# hunt for the vehicle rather than find it in the same place. build_vehicle_list
	# orders by Vehicle name, so this does too; the rows of each vehicle keep the trip
	# order they were saved in.
	vehicle_order.sort()

	for vi, vid in enumerate(vehicle_order):
		v_doc = vehicle_map.get(vid, {})
		v_label = vid
		driver_id = driver_of.get(vid)
		driver = driver_map.get(driver_id) or {}
		driver_name = driver.get("employee_name") or driver_id or "\u2014"
		acc_label = veh_acc_map.get(v_doc.get("location"), v_doc.get("location", ""))
		if acc_label in MAHBOULA_LABELS:
			acc_label = "Mahboula Camp"

		vehicles_list.append({"label": v_label, "startLocation": None})
		_mf = manifests.get(vid)
		v_meta[v_label] = {
			"accommodation": acc_label,
			"driver": driver_name,
			"driver_id": driver_id or "",
			"driver_mobile": driver.get("cell_number") or "",
			"seats": v_doc.get("seats") or 0,
			"capacity": v_doc.get("custom_max_passenger_capacity") or 0,
			"location": v_doc.get("location", ""),
			"license_plate": v_doc.get("license_plate", ""),
			"make": v_doc.get("make", ""),
			# the manifest identifies the bus as "<plate>, <model>", so the
			# model travels with the plate rather than being looked up on site.
			"model": v_doc.get("model", ""),
			"type": v_doc.get("one_fm_vehicle_type", ""),
			# Attendance-check lock state for this vehicle's manifest (MA2-11):
			# active_stop_sequence drives which pickup camp is currently unlocked.
			"manifest": _mf.name if (_mf and not _mf.is_new()) else None,
			"active_stop_sequence": int(_mf.active_stop_sequence or 0) if _mf else 0,
			# Per run, because one vehicle drives several in a day and each checks in
			# on its own - the flat number above locks them all together.
			"active_stop_by_trip": _mf.active_stop_map() if _mf else {},
			# the manifest page badges a merged run and reads its whole
			# itinerary differently. Without these it had no way to tell, so the MIXED
			# badge never rendered and the merged-run attendance rule never applied.
			"trip_direction": (_mf.trip_direction or "") if _mf else "",
			"trip_group": (_mf.trip_group or "") if _mf else "",
		}

		# In the order the bus drives them: the trips of a vehicle by when each one
		# leaves, and the stops of a trip by their place in it. Sorted by the trip group
		# HASH before this, so a 06:48 run could be listed after an 08:27 one - and the
		# vehicle's day then read 08:27 to 07:12, wrapping midnight into 22h 45m.
		v_rows = manifest_row_order(vehicle_items[vid])
		run_departure = _run_departures(v_rows, leg_rows.get(vid, []))

		visits = []
		trans = [{"travelDuration": "0s", "waitDuration": "0s", "travelDistanceMeters": 0}]

		for idx_r, row in enumerate(v_rows):
			dir_key = f"{row.card_id}_{row.direction}"
			info = c_map.get(dir_key)
			if not info:
				continue

			s_idx = info["idx"]
			hc = row.headcount or 0
			i_s = row.start_time or ""
			i_e = row.end_time or ""

			# Calculate duration in seconds. start_time/end_time carry the multi-day
			# lock lifespan in their DATE part, so we take only the time-of-day
			# difference — the run itself is a single-day trip (a 6-day lock is still
			# a ~1h daily ride); otherwise the manifest would report a multi-day
			# travel duration.
			try:
				from datetime import datetime as dt_cls
				dt_start = dt_cls.fromisoformat(i_s.replace("Z", "+00:00")).replace(tzinfo=None)
				dt_end = dt_cls.fromisoformat(i_e.replace("Z", "+00:00")).replace(tzinfo=None)
				d_sec = int((dt_end - dt_start).total_seconds()) % 86400
			except Exception:
				d_sec = 0

			own_dir = _own_dir_by_shipment.get(row.transportation_shipment) \
				or _normalize_direction(row.direction)
			# The camp THIS card boards at, falling back to the run's own departure for a
			# card whose camp has no leg recorded.
			boards_at, alights_at = visit_times(
				i_s, i_e, own_dir,
				camp_departure.get((row.trip_group, row.origin_location))
				or camp_departure.get(row.trip_group),
			)

			# Both stamps are put on the run's own departure day, rolled past midnight,
			# so the page can sort a run's stops on them; their date half is the lock
			# lifespan and says nothing about when the bus is there.
			run_left = run_departure.get(row.trip_group or f"\0{row.card_id}")
			boards_at = _rebase_stamp(boards_at, run_left)
			alights_at = _rebase_stamp(alights_at, run_left)

			visits.append({
				"shipmentIndex": s_idx, "isPickup": True, "startTime": boards_at,
				"loadDemands": {"seats": {"amount": str(hc)}},
				"tripId": row.trip_group or None,
				"tripName": row.trip_name or None,
				"stopIndex": row.stop_index or 0,
				"transitMinutes": row.transit_minutes or 0,
				"bufferMinutes": row.buffer_minutes or 0
			})
			travel_sec = (row.transit_minutes or 0) * 60 or d_sec
			trans.append({
				"travelDuration": f"{travel_sec}s",
				"waitDuration": f"{(row.buffer_minutes or 0) * 60}s",
				"travelDistanceMeters": travel_sec * 10
			})
			visits.append({
				"shipmentIndex": s_idx, "isPickup": False, "startTime": alights_at,
				"loadDemands": {"seats": {"amount": str(-hc)}},
				"tripId": row.trip_group or None,
				"tripName": row.trip_name or None,
				"stopIndex": row.stop_index or 0,
				"transitMinutes": row.transit_minutes or 0,
				"bufferMinutes": row.buffer_minutes or 0
			})

			# Gap to next item
			if idx_r < len(v_rows) - 1:
				nxt = v_rows[idx_r + 1]
				try:
					nxt_start = dt_cls.fromisoformat((nxt.start_time or "").replace("Z", "+00:00")).replace(tzinfo=None)
					# Time-of-day gap only (ignore the multi-day lifespan date part).
					gap = int((nxt_start - dt_end).total_seconds()) % 86400
				except Exception:
					gap = 0
			else:
				gap = 0
			trans.append({
				"travelDuration": f"{gap}s", "waitDuration": "0s",
				"travelDistanceMeters": gap * 8
			})

		if not visits:
			continue

		# Route start/end times. The bus leaves the camp before its first drop and is
		# not done until it is back, so both ends come from the legs no card is filed
		# against where the run has them.
		# Picked by CLOCK time, not by the whole stamp. These stamps
		# carry two things: the TIME is the daily trip window, the DATE is the multi-day
		# lock's lifespan (TR-8). min()/max() over the ISO strings sorts by the lock
		# rather than by when the bus runs, so a vehicle whose rows carry different lock
		# dates had its route span measured between two unrelated days and then reduced
		# modulo a day - which is how VHL-L-0010 reported a Total Time of 1h40 while its
		# Trip Time was 8h07, a bus driving eight hours inside a two-hour shift.
		r_s = _earliest_by_clock(
			[v_rows[0].start_time]
			+ [row.start_time for row in leg_rows.get(vid, [])]
		)
		r_e = _latest_by_clock(
			[v_rows[-1].end_time]
			+ [row.end_time for row in leg_rows.get(vid, [])]
		)
		# Daily route span — time of day only, wrapped at midnight so a run that crosses
		# 00:00 reads as the few hours it is rather than the day it is not.
		tot_ms = _clock_gap(r_s, r_e)
		# Trip Time is each RUN from its departure to its final arrival, added up - which
		# is what the criterion asks for and what the breakdown popover already shows.
		#
		# Summing the rows instead counted a shared stop twice. A merged run sets down and
		# picks up at the same place in the same minute, so it holds two rows over one
		# window: VHL-L-0004's rows added to 12h22 where its seven runs span 12h03, and
		# the header then disagreed with the per-trip breakdown printed underneath it.
		# Row-summing also dropped the camp and home legs, so the figure was wrong in both
		# directions at once and only looked plausible because the errors partly cancelled.
		trip_spans = _trip_clock_spans(v_rows, leg_rows.get(vid, []))
		trip_ms = sum(trip_spans.values())

		MAX_DAY_SEC = 86400
		total_sec = min(int(tot_ms), MAX_DAY_SEC)
		trip_sec = min(int(trip_ms), MAX_DAY_SEC)

		# What each run does either side of its stops: when it leaves, when it is back,
		# and the camp it does both at. Read from the legs no card is filed against, so
		# the driver's page states them instead of settling for the last drop-off and
		# the vehicle's home depot.
		trip_legs = {}
		for leg in leg_rows.get(vid, []):
			if not leg.trip_group:
				continue
			held = trip_legs.setdefault(leg.trip_group, {})
			place = leg.origin_location or leg.stop_location
			if cint(leg.is_home_leg):
				held["arrival"] = leg.end_time or leg.start_time
				held["home"] = place
			else:
				held["departure"] = min(held["departure"], leg.start_time) \
					if held.get("departure") and leg.start_time else \
					(leg.start_time or held.get("departure"))
				held.setdefault("camp", place)
				# In the order the bus loads at them, each with its own departure and
				# report time - the driver's page reads a run as one journey, and a run
				# that loads at two camps leaves the second when it gets there.
				held.setdefault("camps_ordered", []).append({
					"place": place,
					"stop_index": cint(leg.stop_index),
					"departure": leg.start_time,
					"arrival": leg.end_time,
					"qoa_time": str(leg.qoa_time) if leg.qoa_time else None,
					"transit_minutes": leg.transit_minutes or 0,
					"buffer_minutes": leg.buffer_minutes or 0,
				})
				# The driver's report time, which AC 1.2 puts on an accommodation pickup
				# wherever the leg is shown - the manifest included.
				if leg.qoa_time and not held.get("qoa_time"):
					held["qoa_time"] = str(leg.qoa_time)

		for group_key, held in trip_legs.items():
			held.get("camps_ordered", []).sort(key=lambda camp: camp["stop_index"])
			# The badge is the sum of these, so the breakdown under it prints the same
			# seconds rather than measuring the run a second time in another timezone.
			held["span_seconds"] = trip_spans.get(group_key, 0)

		routes.append({
			"vehicleIndex": vi, "vehicleLabel": v_label,
			"vehicleStartTime": r_s, "vehicleEndTime": r_e,
			"tripLegs": trip_legs,
			"visits": visits, "transitions": trans,
			"metrics": {
				"travelDistanceMeters": 0,
				"totalDuration": f"{total_sec}s",
				"travelDuration": f"{trip_sec}s"
			}
		})

	return {
		"status": "ok",
		"plan_name": doc.name,
		"plan_title": doc.title,
		"route_data": {
			"request": {
				"model": {
					"shipments": shipments,
					"vehicles": vehicles_list,
				}
			},
			"response": {
				"routes": routes,
				"skippedShipments": [],
				"metrics": {"totalCost": 0}
			},
			"shipmentEmployees": ship_emp,
			"shipmentReturnEmployees": ship_return_emp,
			"shipmentSiteLocations": ship_site,
			"shipmentShiftNames": ship_shift,
			"shipmentOwnDirections": ship_own_dir,
			"vehicleMeta": v_meta
		},
		# The client cannot read Transportation Settings, so the manifest page gets the
		# state from here; it hides the Rambo chip when the list is already Rambo-only.
		"restrict_reliever_search_to_rambo": cint(
			frappe.db.get_single_value(
				"Transportation Settings", "restrict_reliever_search_to_rambo_employees_only"
			)
		),
	}


@frappe.whitelist()
def create_route_plan(title: str, effective_from: str, effective_until: str = "", is_default: int = 0):
    """Create a new Route Plan and return its name."""
    if not _route_plan_exists():
        frappe.throw(_("Route Plan DocType not found. Please run 'bench migrate' on this site first."))

    doc = frappe.new_doc("Route Plan")
    doc.title = title
    doc.effective_from = effective_from
    doc.effective_until = effective_until or None
    doc.is_default = cint(is_default)
    doc.status = "Draft"
    doc.insert()
    return {
        "status": "ok",
        "plan_name": doc.name,
        "plan_title": doc.title
    }


@frappe.whitelist()
def update_route_plan_status(plan_name: str, new_status: str):
    """Update the status of a Route Plan (Draft / Active / Expired).
    When activating a plan, deactivate any other currently Active plan.
    """
    if not _route_plan_exists():
        frappe.throw(_("Route Plan DocType not found. Please run 'bench migrate' on this site first."))

    # Plans with a running Route Plan Lifecycle instance change status through its task only.
    if active_instance("Route Plan", plan_name):
        frappe.throw(_("Use the Route Plan Status task to change this plan."))

    if new_status not in ("Draft", "Active", "Expired"):
        frappe.throw(_("Invalid status: {0}. Must be Draft, Active, or Expired.").format(new_status))

    doc = frappe.get_doc("Route Plan", plan_name)
    doc.check_permission("write")

    # Deactivate any currently Active plan before activating this one
    if new_status == "Active":
        active_plans = frappe.get_list("Route Plan",
            filters={"status": "Active", "name": ["!=", plan_name]},
            fields=["name"]
        )
        for ap in active_plans:
            frappe.db.set_value("Route Plan", ap.name, "status", "Draft")

    doc.db_set("status", new_status)
    frappe.db.commit()

    return {
        "status": "ok",
        "plan_name": doc.name,
        "new_status": new_status
    }
def _intervals_overlap(a_start, a_end, b_start, b_end):
    """True when [a_start, a_end) and [b_start, b_end) share any time."""
    return a_start < b_end and b_start < a_end


def _hhmm(value):
    """Format a Time / datetime value as HH:MM, or None when it is not set."""
    if value is None:
        return None
    return frappe.utils.get_time(value).strftime("%H:%M")


def _day_window(day, start_time, end_time):
    """Turn a start / end clock time on `day` into datetimes.

    The end moves to the next day when it is not after the start (a night shift).
    """
    from datetime import timedelta

    midnight = frappe.utils.get_datetime(day).replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight + frappe.utils.to_timedelta(start_time)
    end = midnight + frappe.utils.to_timedelta(end_time)
    if not end > start:
        end += timedelta(days=1)
    return start, end


def _fetch_shift_times(shift_names):
    """{Operations Shift name: (start_time, end_time)} for the given names."""
    shift_names = [s for s in set(shift_names) if s]
    if not shift_names:
        return {}

    from frappe.query_builder import DocType

    OperationsShift = DocType("Operations Shift")
    rows = (
        frappe.qb.from_(OperationsShift)
        .select(OperationsShift.name, OperationsShift.start_time, OperationsShift.end_time)
        .where(OperationsShift.name.isin(shift_names))
    ).run(as_dict=True)
    return {s.name: (s.start_time, s.end_time) for s in rows}


def _fetch_rambo_employees():
    """Active Rambo relievers, with the master shift held on the Employee record."""
    from frappe.query_builder import DocType

    Employee = DocType("Employee")
    return (
        frappe.qb.from_(Employee)
        .select(
            Employee.name,
            Employee.employee_name,
            Employee.designation,
            Employee.cell_number,
            Employee.shift,
            Employee.custom_is_rambo_reliever,
        )
        .where(Employee.status == "Active")
        .where(Employee.custom_is_rambo_reliever == 1)
        .orderby(Employee.employee_name)
    ).run(as_dict=True)


def _fetch_shift_working_employees(camps, exclude):
    """Active shift-working employees whose live camp is one of `camps`.

    Same columns as _fetch_rambo_employees. The live camp is the latest Accommodation
    Checkin (IN), resolved by manifest_compiler._live_accommodation. Employees in
    `exclude` are left out.
    """
    camps = {c for c in (camps or []) if c}
    if not camps:
        return []

    from frappe.query_builder import DocType

    from one_fm.one_fm.doctype.transportation_manifest.manifest_compiler import _live_accommodation

    Employee = DocType("Employee")
    query = (
        frappe.qb.from_(Employee)
        .select(
            Employee.name,
            Employee.employee_name,
            Employee.designation,
            Employee.cell_number,
            Employee.shift,
            Employee.custom_is_rambo_reliever,
        )
        .where(Employee.status == "Active")
        .where(Employee.shift_working == 1)
        .orderby(Employee.employee_name)
    )
    exclude = [e for e in (exclude or []) if e]
    if exclude:
        query = query.where(Employee.name.notin(exclude))
    candidates = query.run(as_dict=True)
    if not candidates:
        return []

    live_camp = _live_accommodation([c.name for c in candidates])
    return [c for c in candidates if live_camp.get(c.name) in camps]


def _fetch_roster_rows(employee_ids, date, window_start):
    """Working Employee Schedule rows for `date` and the day before it.

    Rows of the day before are only kept when they run past the start of the trip
    window (a night shift still on when the trip begins).
    """
    from frappe.query_builder import DocType

    previous_day = frappe.utils.add_days(date, -1)
    EmployeeSchedule = DocType("Employee Schedule")
    rows = (
        frappe.qb.from_(EmployeeSchedule)
        .select(
            EmployeeSchedule.employee,
            EmployeeSchedule.date,
            EmployeeSchedule.roster_type,
            EmployeeSchedule.shift,
            EmployeeSchedule.start_datetime,
            EmployeeSchedule.end_datetime,
            EmployeeSchedule.day_off_ot,
        )
        .where(EmployeeSchedule.employee.isin(list(employee_ids)))
        .where(EmployeeSchedule.date.isin([date, previous_day]))
        .where(EmployeeSchedule.employee_availability == "Working")
    ).run(as_dict=True)

    kept = []
    for row in rows:
        if frappe.utils.getdate(row.date) == frappe.utils.getdate(previous_day):
            if (
                window_start is None
                or row.end_datetime is None
                or not frappe.utils.get_datetime(row.end_datetime) > window_start
            ):
                continue
        kept.append(row)
    return kept


def _reliever_context(shift_name, date, row_name):
    """Work out the trip date, the covered shift and the trip's scheduled times.

    With a manifest row the date comes from the manifest's own schedule_date and the
    caller needs read permission on that manifest; without one the caller needs read
    permission on Transportation Manifest in general.

    Returns (date, shift_start, shift_end, trip_times, trip_camps, trip_employees).
    trip_camps are the distinct pickup_accommodation values of the manifest rows that
    share the trip_id; trip_employees are the employees and relievers already on that
    trip (including the covered employee). Without a row there is no trip, so both
    are empty.
    """
    trip_times = []
    trip_camps = []
    trip_employees = set()

    if row_name:
        row = frappe.db.get_value(
            "Transportation Manifest Details",
            row_name,
            ["parent", "operations_shift", "start_time", "end_time", "trip_id", "scheduled_time",
             "employee", "reliever_employee", "pickup_accommodation"],
            as_dict=True,
        )
        if not row:
            frappe.throw(_("Manifest row {0} was not found.").format(row_name), frappe.DoesNotExistError)

        manifest = frappe.get_doc("Transportation Manifest", row.parent)
        manifest.check_permission("read")

        date = manifest.schedule_date
        shift_name = row.operations_shift or shift_name
        shift_start, shift_end = row.start_time, row.end_time

        if row.trip_id:
            trip_rows = [
                d for d in manifest.transportation_manifest_details if d.trip_id == row.trip_id
            ]
            siblings = [d.scheduled_time for d in trip_rows]
        else:
            trip_rows = []
            siblings = [row.scheduled_time]
        trip_times = [frappe.utils.to_timedelta(t) for t in siblings if t is not None]

        # The row itself is always part of the trip, even when it has no trip_id.
        for member in [*trip_rows, row]:
            for value in (member.get("employee"), member.get("reliever_employee")):
                if value:
                    trip_employees.add(value)
            camp = member.get("pickup_accommodation")
            if camp and camp not in trip_camps:
                trip_camps.append(camp)
    else:
        frappe.has_permission("Transportation Manifest", "read", throw=True)
        shift_start = shift_end = None

    if shift_name and (shift_start is None or shift_end is None):
        covered = _fetch_shift_times([shift_name]).get(shift_name)
        if covered:
            shift_start = covered[0] if shift_start is None else shift_start
            shift_end = covered[1] if shift_end is None else shift_end

    return (
        frappe.utils.getdate(date or frappe.utils.today()),
        shift_start,
        shift_end,
        trip_times,
        trip_camps,
        trip_employees,
    )


def _trip_window(date, shift_start, shift_end, trip_times):
    """(start, end) datetimes of the trip, or None when the times are not known.

    Start: the earliest trip stop time, or the covered shift start if earlier.
    End: the covered shift end; without a covered shift, the latest trip stop time.
    """
    starts = [frappe.utils.to_timedelta(t) for t in [*trip_times, shift_start] if t is not None]
    if not starts:
        return None
    start_time = min(starts)
    if shift_end is not None:
        return _day_window(date, start_time, shift_end)
    if not trip_times:
        return None
    # A single-stop trip gives a zero-length window instead of rolling a full day.
    end_time = max(trip_times)
    if end_time == start_time:
        start = frappe.utils.get_datetime(date).replace(hour=0, minute=0, second=0, microsecond=0) + start_time
        return start, start
    return _day_window(date, start_time, end_time)


def _roster_interval(row, shift_times):
    """(start, end) datetimes a roster row occupies, or None when it cannot be told."""
    if row.start_datetime is not None and row.end_datetime is not None:
        return frappe.utils.get_datetime(row.start_datetime), frappe.utils.get_datetime(row.end_datetime)
    times = shift_times.get(row.shift)
    if times and times[0] is not None and times[1] is not None:
        return _day_window(row.date, times[0], times[1])
    return None


def _build_reliever(employee, rows, date, shift_times, window):
    """One reliever's entry, from that employee's Working roster rows."""
    today_rows = [r for r in rows if frappe.utils.getdate(r.date) == date]
    basic = next((r for r in today_rows if r.roster_type == "Basic"), None)
    ot = next((r for r in today_rows if r.roster_type == "Over-Time"), None)

    basic_interval = _roster_interval(basic, shift_times) if basic else None
    ot_interval = _roster_interval(ot, shift_times) if ot else None

    overlap = False
    overlap_note = ""
    if window:
        for r in rows:
            interval = _roster_interval(r, shift_times)
            if interval and _intervals_overlap(interval[0], interval[1], window[0], window[1]):
                overlap = True
                overlap_note = _("{0} shift {1} ({2} - {3}) overlaps the trip window {4} - {5}").format(
                    r.roster_type,
                    r.shift or "",
                    _hhmm(interval[0]),
                    _hhmm(interval[1]),
                    _hhmm(window[0]),
                    _hhmm(window[1]),
                )
                break

    return {
        "name": employee.name,
        "employee_name": employee.employee_name,
        "designation": employee.designation or "",
        "mobile": employee.cell_number or "",
        # Today's Basic roster row only - no fallback to the master shift.
        "shift_name": basic.shift if basic else None,
        "shift_start_time": _hhmm(basic_interval[0]) if basic_interval else None,
        "shift_end_time": _hhmm(basic_interval[1]) if basic_interval else None,
        "master_shift": employee.shift or None,
        # Lets the manifest page filter by Rambo without a call per card.
        "is_rambo_reliever": bool(employee.get("custom_is_rambo_reliever")),
        "ot_shift": ot.shift if ot else None,
        "ot_start_time": _hhmm(ot_interval[0]) if ot_interval else None,
        "ot_end_time": _hhmm(ot_interval[1]) if ot_interval else None,
        "is_ot": bool(ot) or bool(basic and basic.day_off_ot),
        "has_roster": bool(today_rows),
        "overlap": overlap,
        "overlap_note": overlap_note,
    }


def _refused_by_manifest(row_name, date, trip_times, candidates) -> set:
    """Candidates TransportationManifest.validate_relievers would refuse for this row.

    Covers its manifest checks: a passenger of the same manifest, someone Absent or
    replaced on any manifest of the date, an approved leave, and an overlapping trip on
    another manifest.
    """
    from frappe.query_builder import DocType

    from one_fm.one_fm.doctype.transportation_manifest.transportation_manifest import booking_clashes

    if not candidates:
        return set()

    manifest = frappe.db.get_value("Transportation Manifest Details", row_name, "parent")
    refused = set(
        frappe.get_all(
            "Transportation Manifest Details",
            filters={"parent": manifest, "employee": ["in", candidates]},
            pluck="employee",
        )
    )

    Manifest = DocType("Transportation Manifest")
    Detail = DocType("Transportation Manifest Details")
    refused.update(
        row.employee
        for row in (
            frappe.qb.from_(Detail)
            .join(Manifest).on(Detail.parent == Manifest.name)
            .select(Detail.employee)
            .where(Manifest.schedule_date == date)
            .where(Detail.employee.isin(candidates))
            .where((Detail.attendance_status == "Absent") | (Detail.requires_reliever == 1))
        ).run(as_dict=True)
    )

    refused.update(
        frappe.get_all(
            "Leave Application",
            filters={
                "employee": ["in", candidates],
                "workflow_state": "Approved",
                "from_date": ["<=", date],
                "to_date": [">=", date],
            },
            pluck="employee",
        )
    )

    window = (min(trip_times), max(trip_times)) if trip_times else None
    refused.update(booking_clashes(candidates, date, manifest, window))
    return refused


@frappe.whitelist()
def get_available_rambo_relievers(shift_name: str = None, date: str = None, row_name: str = None):
    """
    Fetch available relievers for a trip date.

    The candidate pool depends on Transportation Settings, "Restrict Reliever Search
    to Rambo Employees Only":
    - checked: Active employees with custom_is_rambo_reliever = 1;
    - unchecked: Active shift-working employees whose live camp is one of the trip's
      pickup camps, excluding the covered employee, everyone already on the trip and
      anyone rostered Working on a shift that overlaps the trip window. Without
      row_name there is no trip, so nothing is returned.

    Each candidate is enriched with that day's roster (Employee Schedule): the Basic
    shift and its timing, any Over-Time shift, and whether the roster overlaps the
    trip window.

    When row_name (a Transportation Manifest Details row) is given, the date is the
    manifest's schedule_date and the covered shift / trip times come from that row.
    Otherwise shift_name and date are used as before.

    For Rambo relievers, overlap is a warning only - they are never filtered out.
    Results are sorted with non-overlapping, rostered relievers first.
    """
    date, shift_start, shift_end, trip_times, trip_camps, trip_employees = _reliever_context(
        shift_name, date, row_name
    )

    restrict_to_rambo = cint(
        frappe.db.get_single_value(
            "Transportation Settings", "restrict_reliever_search_to_rambo_employees_only"
        )
    )
    if restrict_to_rambo:
        rambos = _fetch_rambo_employees()
    elif row_name:
        rambos = _fetch_shift_working_employees(trip_camps, trip_employees)
    else:
        rambos = []
    if not rambos:
        return []

    window = _trip_window(date, shift_start, shift_end, trip_times)
    roster_rows = _fetch_roster_rows([r.name for r in rambos], date, window[0] if window else None)

    rows_by_employee = {}
    for r in roster_rows:
        rows_by_employee.setdefault(r.employee, []).append(r)

    shift_times = _fetch_shift_times([r.shift for r in roster_rows])

    result = [
        _build_reliever(r, rows_by_employee.get(r.name, []), date, shift_times, window)
        for r in rambos
    ]
    if not restrict_to_rambo:
        # Assigning a regular employee overwrites their own roster for the day.
        result = [r for r in result if not r["overlap"]]
    if row_name:
        refused = _refused_by_manifest(row_name, date, trip_times, [r["name"] for r in result])
        result = [r for r in result if r["name"] not in refused]
    result.sort(key=lambda x: (x["overlap"], not x["has_roster"], x["employee_name"] or ""))
    return result


def _unmerge_unmixed_placements(items) -> None:
    """A card no longer placed as part of a merged run is no longer merged.

    The operator breaks a merge by taking one stop out of the run: what is left may
    travel only one way, and every remaining card's shipment is still flagged Mixed.

    Two things had to be true for this to work and neither was:

    * It has to run BEFORE the rows are written. A row's direction is read off its
      shipment (`_assignment_direction`), so unmerging afterwards left the row saying
      MIXED while the shipment said Outward - the block came back Mixed on the next
      load and only corrected itself on a second save.
    * It has to run for a card whose shipment and placement DISAGREE. The old rule sat
      in `_sync_shipment_statuses` and only considered cards it had just counted as
      Assigned, which requires the shipment's own direction to match the direction it
      was placed in - so it skipped every card that was still flagged Mixed, which is
      the only kind there was anything to repair.
    """
    from one_fm.one_fm.doctype.transportation_shipment.transportation_shipment import (
        unmerge_trip_shipment,
    )

    placed = {}
    for item in items:
        name = _shipment_from_card_id(item.get("cardId", ""))
        if name:
            placed.setdefault(name, set()).add(
                _normalize_direction(item.get("direction", ""))
            )

    for name, placed_dirs in placed.items():
        # MIXED on any of its blocks means the card is still riding a merged run.
        if "MIXED" not in placed_dirs and frappe.db.exists("Transportation Shipment", name):
            unmerge_trip_shipment(name)


def _shipment_direction_flags(items) -> dict:
    """{shipment: OUTBOUND|RETURN|MIXED} for every card being saved.

    Read in one query rather than per row: a full month's canvas is hundreds of items.
    """
    names = {
        _shipment_from_card_id(item.get("cardId", ""))
        for item in items
        if _shipment_from_card_id(item.get("cardId", ""))
    }
    if not names:
        return {}

    return {
        row.name: _normalize_direction(row.trip_direction)
        for row in frappe.get_all(
            "Transportation Shipment",
            filters={"name": ["in", list(names)]},
            fields=["name", "trip_direction"],
        )
    }


def _assignment_direction(item, shipment_direction: str) -> str:
    """The direction a row is written with.

    Taken from the card's own Transportation Shipment rather than from whatever the
    canvas sent, which is what "auto-fetched from the Transportation Shipment card"
    asks for. The two sides use different vocabularies - the shipment says Outward,
    the assignment says OUTBOUND - so this is a mapping and not a fetch_from; declaring
    one would write "Outward" into a Select that does not offer it.

    A merged card carries MIXED, so every row of one merged trip agrees on it without
    the canvas having to say so.

    Falls back to the canvas value when the shipment cannot be read - a row placed by
    hand with no shipment link still has a direction worth keeping.
    """
    if shipment_direction:
        return shipment_direction

    return _normalize_direction(item.get("direction", ""))


def _with_stop_indexes(items):
    """Number the stops of each merged trip 1, 2, 3... in chronological order.

    A merged trip's rows have to carry an explicit position, because the manifest and the
    per-leg capacity walk both read the run in stop order and neither can infer it from
    table order. The canvas sends stopIndex for the multi-stop cards it already sequences;
    a trip merged by dropping one card onto another has no index yet, so the order is
    derived from the start times the modal produced.

    Only rows sharing a trip_group are numbered. A standalone card is its own trip and its
    index is left exactly as the canvas sent it.
    """
    grouped = {}
    for item in items:
        group = item.get("tripId")
        if group:
            grouped.setdefault(group, []).append(item)

    for members in grouped.values():
        if len(members) < 2:
            continue
        # Sorted on the start the modal computed; a member with no start sorts last so it
        # cannot silently take the head of the run.
        ordered = sorted(members, key=lambda i: (not i.get("start"), i.get("start") or "", i.get("cardId", "")))
        for position, member in enumerate(ordered, start=1):
            member["stopIndex"] = position

    return items


def _inherit_trip_identity(manifest_doc, assignment_rows) -> bool:
    """Copy the run's direction and trip group onto the manifest header.

    A vehicle running a merged trip produces a Mixed manifest carrying the same
    trip_group as the plan, so a manifest can be traced back to the schedule block it
    came from. Only a merged run has a group key; a plain outbound or return run has
    nothing to share and leaves it empty.

    Returns whether anything changed, so the caller only saves when it has to.
    """
    directions = {(row.direction or "").upper() for row in assignment_rows if row.direction}
    if not directions:
        return False

    if "MIXED" in directions:
        trip_direction = "Mixed"
        # Every row of one merged trip carries the same key; taking the
        # first non-empty one is enough and does not depend on row order.
        trip_group = next(
            (row.trip_group for row in assignment_rows
             if (row.direction or "").upper() == "MIXED" and row.trip_group),
            None,
        )
    else:
        trip_direction = "Return" if directions == {"RETURN"} else "Outward"
        trip_group = None

    changed = False
    if manifest_doc.get("trip_direction") != trip_direction:
        manifest_doc.trip_direction = trip_direction
        changed = True
    if trip_group and manifest_doc.get("trip_group") != trip_group:
        manifest_doc.trip_group = trip_group
        changed = True

    return changed


def _local_seconds(stamp):
    """A stored UTC timeline stamp as seconds past midnight in the site's timezone.

    Rows carry UTC (``2026-08-18T11:15:00.000Z``) while the shift times, the QOA report
    time and everything a driver reads are local, so the two have to be reconciled once,
    here, rather than in each caller.
    """
    if not stamp:
        return None
    try:
        import pytz

        text = str(stamp).replace("T", " ").replace("Z", "").split(".")[0]
        utc = pytz.utc.localize(frappe.utils.get_datetime(text))
        site_tz = pytz.timezone(frappe.db.get_single_value("System Settings", "time_zone") or "UTC")
        local = utc.astimezone(site_tz)
        return local.hour * 3600 + local.minute * 60 + local.second
    except Exception:
        return None


def _time_field(seconds):
    """Seconds past midnight as ``HH:MM:SS`` for a Time column, or None."""
    if seconds is None:
        return None
    seconds = int(seconds) % 86400
    return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"


def _stamp_leg_details(rows, leg_timings=None) -> list:
	"""Write each leg's own facts onto its assignment row; return the run's camp-leg rows.

	``rows`` are the card rows of the runs being saved, stamped in place. The camp legs of
	those runs come back as dicts for the caller to store.

	The row stays one per card - that is what carries the shipment link and the roster -
	but the numbers on it come from the run's physical stops, which is what the bus
	actually does and what the trip modal shows. A card is served at one stop: an
	outward card where its riders are put down, a return card where they are collected.
	That stop's index, action and running load are what the row records, so the plan, the
	modal and the manifest all describe the same run.

	QOA stays with the outward rows: their riders report at the camp they board from, and
	the camp stop itself has no row of its own. Only the first card out of a given camp
	reports - riders from two cards at one camp board together, once.
	"""
	from one_fm.one_fm.doctype.transportation_shipment.transportation_shipment import (
		CAMP_STOP,
		build_itinerary,
		own_direction,
		run_order,
		walk_occupancy,
	)

	def _boards(card):
		return own_direction(card) == "RETURN"
	from one_fm.operations.doctype.route_plan.route_plan import _cards_for_itinerary

	# Rebuilt from the card rows every time: a camp leg is derived from the run, so a stale
	# one left behind by a card that has since moved would describe a stop the bus no
	# longer makes.
	rows = [row for row in rows if row.vehicle and not cint(row.get("is_camp_leg"))]
	if not rows:
		return []

	known_places = {}

	def is_location(place):
		"""Whether ``place`` names a Location, asked once per place rather than per row."""
		if place not in known_places:
			known_places[place] = bool(place) and bool(frappe.db.exists("Location", place))
		return known_places[place]

	camp_legs = []

	limits = {
		v.name: passenger_capacity(v.seats, v.custom_includes_driver_seat)
		for v in frappe.get_all(
			"Vehicle",
			filters={"name": ["in", list({row.vehicle for row in rows})]},
			fields=["name", "seats", "custom_includes_driver_seat"],
		)
	}
	buffer_minutes = qoa_buffer_minutes()

	runs = {}
	for row in rows:
		runs.setdefault((row.vehicle, row.trip_group or f"\0{row.card_id}"), []).append(row)

	for (vehicle, _group), run in runs.items():
		group_key = _group if not _group.startswith("\0") else run[0].card_id
		cards = _cards_for_itinerary(run)
		by_name = {card.name: card for card in cards}
		# In the order the operator has the run on the lane, not the order the cards'
		# own shift times imply. Re-deriving it here put a stop dragged in the drawer
		# straight back where it started, on the very next save.
		ordered = sorted(
			[row for row in run if row.transportation_shipment in by_name],
			key=lambda row: run_order(
				by_name[row.transportation_shipment], _local_seconds(row.start_time)
			),
		)
		if not ordered:
			continue

		itinerary = build_itinerary([by_name[row.transportation_shipment] for row in ordered])
		_peak, _worst, per_stop = walk_occupancy(itinerary)

		# The stop that serves each card: an outward card where its riders are put down,
		# a return card where they are collected. A return card also appears at the home
		# stop, where it is only being delivered - taking that one would file every
		# return leg against the ride home.
		serves = {}
		for position, stop in enumerate(itinerary):
			if stop["kind"] == CAMP_STOP:
				continue
			for card in stop["dropping"]:
				if not _boards(card):
					serves[card.name] = (stop, per_stop[position])
			for card in stop["boarding"]:
				serves[card.name] = (stop, per_stop[position])

		# The first card out of each camp, and when the bus leaves each one. A run can
		# load at more than one camp, and it leaves the second when it gets there - not
		# when it left the first. Stamping the stated departure on every camp had two
		# camps of one run both reporting at 07:45 on the driver's page, and gave the
		# second camp a QOA measured off a site it reaches an hour later.
		held = (leg_timings or {}).get(group_key, {})
		camp_first, camp_departs = {}, _walk_camp_departures(
			itinerary, ordered, _local_seconds(held.get("departure")), held.get("camps") or {}
		)
		for stop in itinerary:
			if stop["kind"] != CAMP_STOP or stop["place"] in camp_first:
				continue
			boarding = [card.name for card in stop["boarding"]]
			camp_first[stop["place"]] = boarding[0] if boarding else None

		for row in ordered:
			card = by_name[row.transportation_shipment]
			boards = _boards(card)
			served = serves.get(card.name)
			if not served:
				continue
			stop, onboard = served

			row.max_passenger_capacity = limits.get(vehicle) or 0
			row.stop_index = stop["stop_index"]
			row.action_type = stop["action_type"]
			row.current_passenger_count = onboard
			row.boarding_count = cint(row.headcount) if boards else 0
			row.drop_off_count = 0 if boards else cint(row.headcount)
			row.is_accommodation_origin = 0 if boards else 1
			origin = stop["place"] if boards else _camp_place_for(card)
			row.origin_location = origin if is_location(origin) else None
			row.shift_start_time = card.start_time
			departs = _local_seconds(row.start_time)
			arrives = _local_seconds(row.end_time)
			row.is_next_day = (
				1 if (departs is not None and arrives is not None and arrives < departs) else 0
			)
			# The camp reports before the run leaves IT, not before this card's own leg.
			place = None if boards else _camp_place_for(card)
			row.qoa_time = None
			if place and camp_first.get(place) == card.name and camp_departs.get(place) is not None:
				row.qoa_time = _time_field(camp_departs[place] - buffer_minutes * 60)

		camp_legs.extend(_camp_leg_rows(itinerary, ordered, per_stop, vehicle,
										camp_departs, buffer_minutes, limits, group_key,
										(leg_timings or {}).get(group_key, {}), is_location))

	return camp_legs


CAMP_LEG_PREFIX = "CAMPLEG"


def camp_leg_group(card_id) -> str:
	"""The run a camp leg belongs to, read back out of its card id."""
	return str(card_id or "").split("|")[1] if "|" in str(card_id or "") else ""


def _walk_camp_departures(itinerary, ordered, departure, minutes) -> dict:
	"""{camp place: when the bus leaves it}, chained through the camps in order.

	The camps are the front of a run: the bus loads at each in turn and only then calls
	at its first site. So the second camp's departure is the first one's plus the drive
	between them, and the chain has to land on the first card's own start - which is
	where the canvas already put it, from the same numbers.

	Falls back to the first card's start for every camp when no departure was stated,
	which is a run saved before the camp legs were recorded.
	"""
	from one_fm.one_fm.doctype.transportation_shipment.transportation_shipment import CAMP_STOP

	camps, seen = [], set()
	for stop in itinerary:
		if stop["kind"] == CAMP_STOP and stop["place"] not in seen:
			seen.add(stop["place"])
			camps.append(stop["place"])
	if not camps:
		return {}

	first_stop = next(
		(_local_seconds(row.start_time) for row in ordered
		 if _local_seconds(row.start_time) is not None), None
	)
	if departure is None:
		return {place: first_stop for place in camps}

	departs, cursor = {}, departure
	for place in camps:
		departs[place] = cursor
		leg = (minutes.get(place) or {})
		cursor += (cint(leg.get("transit_minutes")) + cint(leg.get("buffer_minutes"))) * 60

	# The last camp hands over to the first site. If the minutes do not add up to it -
	# a leg never timed - the chain still ends where the run really starts calling.
	if first_stop is not None and camps:
		last = camps[-1]
		if departs[last] > first_stop:
			departs[last] = first_stop
	return departs


def _time_stamp(ordered, seconds):
	"""A local second-of-day put back onto the run's own date, stored as the rows are.

	The rows carry UTC and everything a driver reads is local, so a time worked out in
	local seconds has to travel back the same way `_local_seconds` brought it out.
	"""
	if seconds is None or not ordered:
		return None
	anchor = ordered[0].start_time
	base = _local_seconds(anchor)
	if base is None:
		return None
	from datetime import timedelta as _delta

	text = str(anchor).replace("T", " ").replace("Z", "").split(".")[0]
	moved = frappe.utils.get_datetime(text) + _delta(seconds=seconds - base)
	return moved.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _camp_leg_rows(itinerary, ordered, per_stop, vehicle, camp_departs,
				   buffer_minutes, limits, group_key, minutes=None, is_location=None) -> list:
	"""The rows for the stops no card is filed against: the camps the bus loads at.

	A card row records the leg out of the stop that SERVES it - where an outward card's
	riders are put down, where a return card's are collected. Nothing serves a camp, so
	the drive out of it had nowhere to be recorded: the Trip Builder accepted minutes for
	it and the plan forgot them, and re-opening the run put that leg back on a default
	nobody chose, moving every stop after it.

	The shipment link is filled in from the first card boarding there, so the row can be
	traced back to a journey, but the row is a description of the run and never a
	placement - `card_rows` keeps it out of every count and every itinerary.
	"""
	from one_fm.one_fm.doctype.transportation_shipment.transportation_shipment import (
		CAMP_STOP,
		HOME_STOP,
	)

	rows = []
	seen = set()
	first = ordered[0]
	camp_order = [
		stop["place"] for n, stop in enumerate(itinerary)
		if stop["kind"] == CAMP_STOP
		and stop["place"] not in {s["place"] for s in itinerary[:n] if s["kind"] == CAMP_STOP}
	]
	for position, stop in enumerate(itinerary):
		homeward = stop["kind"] == HOME_STOP
		if not homeward and (stop["kind"] != CAMP_STOP or stop["place"] in seen):
			continue
		seen.add(stop["place"])
		boarding = [card.name for card in stop["boarding"]]
		serving = next((row for row in ordered if row.transportation_shipment in boarding), None)
		departs = None if homeward else camp_departs.get(stop["place"])
		held = (
			((minutes or {}).get("home") or {}) if homeward
			else ((minutes or {}).get("camps") or {}).get(stop["place"]) or {}
		)
		# Where this camp hands over: the next camp, or the first site if it is the last.
		next_departure = next(
			(camp_departs[place] for place in camp_order[camp_order.index(stop["place"]) + 1:]
			 if place in camp_departs), None
		) if not homeward and stop["place"] in camp_order else None
		# The ride home is the last thing the bus does and nothing is dropped there, so
		# without a row of its own the run simply stopped at its last site and the drawer
		# had nothing to show for the drive back. The camps are the front of it, each
		# leaving when the bus gets there and handing over to the next stop.
		window = (
			(ordered[-1].end_time, (minutes or {}).get("arrival")) if homeward
			else (_time_stamp(ordered, camp_departs.get(stop["place"])) or first.start_time,
				  # The last camp hands over to the first SITE, not to the card that
				  # happens to board there - that one can be dropped much later.
				  _time_stamp(ordered, next_departure) or first.start_time)
		)
		rows.append({
			"card_id": f"{CAMP_LEG_PREFIX}|{group_key}|{stop['stop_index']}",
			"is_home_leg": 1 if homeward else 0,
			"is_camp_leg": 1,
			"transportation_shipment": serving.transportation_shipment if serving else None,
			"vehicle": vehicle,
			"direction": (serving or first).direction,
			"trip_group": (serving or first).trip_group,
			"trip_name": (serving or first).trip_name,
			"stop_index": stop["stop_index"],
			"action_type": stop["action_type"],
			"origin_location": (
				stop["place"] if (is_location or _is_location)(stop["place"]) else None
			),
			"stop_location": stop["place"],
			"accommodation": stop["place"],
			"is_accommodation_origin": 1,
			"boarding_count": stop["boarding_count"],
			"drop_off_count": stop["drop_off_count"],
			"current_passenger_count": per_stop[position],
			"max_passenger_capacity": limits.get(vehicle) or 0,
			# Not a placement: a camp row that carried riders would count them a second
			# time in every report that sums the column.
			"headcount": 0,
			# The run's departure, so it survives a reload as a decision rather than
			# being guessed at from where the first block happens to sit.
			"start_time": window[0],
			"end_time": window[1],
			"transit_minutes": cint(held.get("transit_minutes")),
			"buffer_minutes": cint(held.get("buffer_minutes")),
			"qoa_time": (
				_time_field(departs - buffer_minutes * 60) if departs is not None else None
			),
		})
	return rows


def _is_location(place) -> bool:
	return bool(place) and bool(frappe.db.exists("Location", place))


def _trip_clock_spans(card_rows, leg_rows) -> dict:
	"""``{trip group: seconds}`` - each run from its departure to its final arrival.

	A run is every row sharing a ``trip_group``, camp and home legs included - the bus
	leaves the camp before its first drop and is not done until it is back, so both
	belong to how long the run took. A row with no group is a run of its own, keyed by
	identity so two of them never merge.

	Time of day only: the DATE half of these stamps
	is the multi-day lock's lifespan, not the day the bus runs.

	Returned per run rather than as a bare total so the manifest's breakdown can print
	the SAME number the badge is summed from. Measuring it twice is how they came to
	disagree: the badge is computed here, in UTC, where a run from 22:40 to 00:30 Kuwait
	does not cross midnight at all - and the page re-derived it in Asia/Kuwait, where it
	does. One number, sent once, cannot drift.
	"""
	spans = {}
	for index, row in enumerate(list(card_rows) + list(leg_rows)):
		if not row.start_time:
			continue
		key = row.trip_group or f"\0row-{index}"
		starts, ends = spans.setdefault(key, ([], []))
		starts.append(row.start_time)
		ends.append(row.end_time or row.start_time)

	return {
		key: _clock_gap(_earliest_by_clock(starts), _latest_by_clock(ends))
		for key, (starts, ends) in spans.items()
	}


def _camp_place_for(card):
	"""The Location standing for a card's camp, or its readable name."""
	if not card.accommodation:
		return None
	return frappe.db.get_value(
		"Accommodation", card.accommodation, "transport_stop_location"
	) or card.accommodation_name or card.accommodation
