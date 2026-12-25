# Copyright (c) 2026, One FM and contributors
# For license information, please see license.txt

"""Server-side data provider for the Manpower Management page (phase 1).

The page is read only. One call, ``get_data``, returns everything it shows:

    Total required  - working posts, day-off relief and leave relief from the
                      service lines of every Active contract
    Staff           - employees whose status is Active, Vacation or Not Returned
                      from Leave and whose project has an Active contract
    Cover pools     - subcontract staff, ticked relievers and last month's overtime
    Day series      - staff and subcontract staff for each day, from twelve months
                      back to three months ahead

Days up to today are rebuilt from Date of Joining and Relieving Date. Days after
today move only with what ERPNext already holds: dated arrivals and approved
resignations. Nothing is estimated; where ERPNext holds no data the page says so.

Project and employment type are read as they are today, because ERPNext does not
keep what they were on a past day. The history is therefore close, not exact.
"""

import datetime

import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, get_first_day, get_last_day, getdate, nowdate

PAGE = "manpower-management"

# Assumptions of the Total Manpower Required report (agreed 21 Nov 2026).
MONTH_DAYS = 30
DAYS_OFF = 4
LEAVE_DAYS = 30

STAFF_STATUSES = ("Active", "Vacation", "Not Returned from Leave")
SUBCONTRACT_TYPE = "Subcontractor"
HISTORY_MONTHS = 12
FORWARD_MONTHS = 3
# Subcontract staff are read against these shares of staff on the day.
SUBCONTRACT_LOW = 0.05
SUBCONTRACT_HIGH = 0.10

RELIEVER_FIELDS = {
	"day_off_relievers": "custom_is_reliever",
	"weekend_relievers": "custom_is_weekend_reliever",
	"rambo_relievers": "custom_is_rambo_reliever",
}


# ---------------------------------------------------------------------------
# Rules (no database access, so they can be tested on their own)
# ---------------------------------------------------------------------------


def item_days(item_code: str | None) -> int | None:
	"""Days a month an item code covers, read from a token such as ``30DY``."""
	for token in (item_code or "").split("-"):
		if token.endswith("DY") and token[:-2].isdigit():
			return cint(token[:-2])
	return None


def line_requirement(line: dict) -> dict:
	"""Working posts, day-off relief and leave relief of one contract service line.

	The same calculation as the Total Manpower Required report: a person works
	26 days of a 30-day month, so a post covered more than 26 days needs day-off
	relief for the rest (Manpower lines need none), and everyone takes 30 days
	of leave in a 312-day year.
	"""
	posts = flt(line.get("posts"))
	duty_month = MONTH_DAYS - DAYS_OFF
	leave_factor = LEAVE_DAYS / (duty_month * 12 - LEAVE_DAYS)
	if line.get("off_type") == "Full Month":
		cover = MONTH_DAYS
	elif line.get("off_type") == "Days Off":
		days = cint(line.get("no_of_days_off"))
		cover = MONTH_DAYS - (4 * days if line.get("days_off_category") == "Weekly" else days)
	else:
		cover = item_days(line.get("item_code")) or MONTH_DAYS
	if line.get("service_type") == "Manpower":
		day_off = 0.0
	else:
		day_off = posts * max(0, cover - duty_month) / duty_month
	leave = (posts + day_off) * leave_factor
	return {"posts": posts, "day_off": round(day_off, 4), "leave": round(leave, 4)}


def summarise_required(lines: list[dict]) -> dict:
	"""Totals of the service lines, and one row per project (largest first)."""
	totals = {"contracts": 0, "lines": 0, "relief_lines": 0, "posts": 0.0, "day_off": 0.0, "leave": 0.0}
	projects: dict[str, dict] = {}
	contracts = set()
	for line in lines:
		if (line.get("item_type") or "Service") == "Items":
			continue
		need = line_requirement(line)
		contracts.add(line.get("contract"))
		totals["lines"] += 1
		totals["relief_lines"] += 1 if need["day_off"] > 0 else 0
		name = line.get("project") or _("(no project)")
		row = projects.setdefault(
			name, {"project": name, "lines": 0, "posts": 0.0, "day_off": 0.0, "leave": 0.0}
		)
		row["lines"] += 1
		for key in ("posts", "day_off", "leave"):
			totals[key] += need[key]
			row[key] += need[key]
	totals["contracts"] = len(contracts)
	rows = []
	for row in projects.values():
		for key in ("posts", "day_off", "leave"):
			row[key] = round(row[key], 4)
		row["total"] = round(row["posts"] + row["day_off"] + row["leave"], 4)
		rows.append(row)
	rows.sort(key=lambda r: (-r["total"], r["project"]))
	for key in ("posts", "day_off", "leave"):
		totals[key] = round(totals[key], 4)
	totals["total"] = round(totals["posts"] + totals["day_off"] + totals["leave"], 4)
	return {"totals": totals, "projects": rows}


def presence(employee: dict, today: datetime.date) -> tuple[datetime.date, datetime.date | None] | None:
	"""First and last day an employee is counted, or None when never counted.

	Staff are counted from their joining date and have no last day. Someone who
	has left is counted up to the day before their relieving date. Any other
	status (for example Absconding or Court Case) is not counted.
	"""
	joined = employee.get("date_of_joining")
	if employee.get("status") in STAFF_STATUSES:
		return (min(joined, today) if joined else today, None)
	relieved = employee.get("relieving_date")
	if employee.get("status") == "Left" and joined and relieved and joined < relieved <= today:
		return (joined, relieved - datetime.timedelta(days=1))
	return None


def history_days(employees: list[dict], start: datetime.date, today: datetime.date) -> list[list[int]]:
	"""``[staff, subcontract staff, arriving, exiting]`` for each day from start to today."""
	span = (today - start).days + 1
	joined = [0] * span
	left = [0] * span
	sub_change = [0] * span
	staff = subcontract = 0
	day_before = start - datetime.timedelta(days=1)
	for employee in employees:
		interval = presence(employee, today)
		if not interval:
			continue
		first, last = interval
		if last is not None and last < day_before:
			continue
		is_sub = 1 if employee.get("employment_type") == SUBCONTRACT_TYPE else 0
		if first < start:
			staff += 1
			subcontract += is_sub
		else:
			joined[(first - start).days] += 1
			sub_change[(first - start).days] += is_sub
		if last is not None:
			gone = (last - start).days + 1
			left[gone] += 1
			sub_change[gone] -= is_sub
	days = []
	for index in range(span):
		staff += joined[index] - left[index]
		subcontract += sub_change[index]
		days.append([staff, subcontract, joined[index], left[index]])
	return days


def forward_days(
	last_day: list[int],
	today: datetime.date,
	end: datetime.date,
	arrivals: dict[datetime.date, int],
	exits: dict[datetime.date, int],
	subcontract_exits: dict[datetime.date, int],
) -> list[list[int]]:
	"""The days after today: staff move only with dated arrivals and approved exits.

	Today's count is read from the records as they stand, so a move dated today
	shows on the next day.
	"""
	tomorrow = today + datetime.timedelta(days=1)

	def moves(by_day: dict, day: datetime.date) -> int:
		return by_day.get(day, 0) + (by_day.get(today, 0) if day == tomorrow else 0)

	staff, subcontract = last_day[0], last_day[1]
	days = []
	for offset in range(1, (end - today).days + 1):
		day = today + datetime.timedelta(days=offset)
		arriving, exiting = moves(arrivals, day), moves(exits, day)
		staff += arriving - exiting
		subcontract -= moves(subcontract_exits, day)
		days.append([staff, subcontract, arriving, exiting])
	return days


def contract_dates(
	contracts: list[dict], posts: dict[str, float], today: datetime.date, end: datetime.date
) -> dict:
	"""Active contracts ending from today to the last day shown, already past their end date, or yet to start."""
	out = {"ending": 0, "ending_auto": 0, "ending_auto_posts": 0.0, "ending_other_posts": 0.0}
	out.update({"past_end": 0, "starting_later": 0, "starting_later_posts": 0.0})
	for contract in contracts:
		held = posts.get(contract.get("name"), 0)
		ends = getdate(contract["end_date"]) if contract.get("end_date") else None
		if ends and ends < today:
			out["past_end"] += 1
		elif ends and ends <= end:
			out["ending"] += 1
			out["ending_auto"] += 1 if cint(contract.get("is_auto_renewal")) else 0
			out["ending_auto_posts" if cint(contract.get("is_auto_renewal")) else "ending_other_posts"] += (
				held
			)
		if contract.get("start_date") and getdate(contract["start_date"]) > today:
			out["starting_later"] += 1
			out["starting_later_posts"] += held
	return out


def tally(dates: list) -> dict[datetime.date, int]:
	"""How many of the given dates fall on each day."""
	counts: dict[datetime.date, int] = {}
	for value in dates:
		day = getdate(value)
		counts[day] = counts.get(day, 0) + 1
	return counts


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def _check_access() -> None:
	"""The page's own roles decide who may read its figures."""
	if not frappe.get_doc("Page", PAGE).is_permitted():
		frappe.throw(_("You do not have access to the Manpower Management page."), frappe.PermissionError)


def _fields_present(doctype: str, fieldnames) -> list[str]:
	meta = frappe.get_meta(doctype)
	return [fieldname for fieldname in fieldnames if meta.has_field(fieldname)]


def _contract_lines() -> list[dict]:
	"""Service lines of every Active contract, with the contract's own dates."""
	contract = frappe.qb.DocType("Contracts")
	line = frappe.qb.DocType("Contract Items Operation")
	return (
		frappe.qb.from_(contract)
		.join(line)
		.on(
			(line.parent == contract.name)
			& (line.parenttype == "Contracts")
			& (line.parentfield == "contract_items_operation")
		)
		.select(
			contract.name.as_("contract"),
			contract.project,
			line.item_code,
			line.item_type,
			line.field("count").as_("posts"),
			line.service_type,
			line.off_type,
			line.days_off_category,
			line.no_of_days_off,
		)
		.where(contract.workflow_state == "Active")
	).run(as_dict=True)


def _employees(projects: list[str], reliever_fields: list[str]) -> list[dict]:
	"""Everyone ever placed on a contracted project, including those who have left."""
	if not projects:
		return []
	fields = ["name", "status", "employment_type", "date_of_joining", "relieving_date", *reliever_fields]
	return frappe.get_all("Employee", filters={"project": ["in", projects]}, fields=fields)


def _overtime(projects: list[str], today: datetime.date) -> dict:
	"""Overtime days worked in the last full month on contracted projects."""
	first = get_first_day(add_months(today, -1))
	last = get_last_day(first)
	period = {"from": str(first), "to": str(last), "days_in_period": (last - first).days + 1}
	period["divisor"] = period["days_in_period"] * (MONTH_DAYS - DAYS_OFF) / MONTH_DAYS
	if not projects or len(_fields_present("Attendance", ("roster_type", "day_off_ot", "project"))) < 3:
		return {**period, "recorded": False, "dsot_days": 0, "day_off_ot_days": 0}
	base = {
		"docstatus": 1,
		"status": "Present",
		"attendance_date": ["between", [first, last]],
		"project": ["in", projects],
	}
	dsot = frappe.db.count("Attendance", {**base, "roster_type": "Over-Time"})
	# A double shift on a day off counts once, as a double shift.
	day_off_ot = frappe.db.count("Attendance", {**base, "day_off_ot": 1}) - frappe.db.count(
		"Attendance", {**base, "day_off_ot": 1, "roster_type": "Over-Time"}
	)
	return {**period, "recorded": True, "dsot_days": dsot, "day_off_ot_days": day_off_ot}


def _exits(today: datetime.date, end: datetime.date, staff: dict[str, dict]) -> dict:
	"""Approved resignations with a relieving date from today, and those still pending."""
	approved = frappe.get_all(
		"Employee Resignation",
		filters={"docstatus": 1, "status": "Approved", "relieving_date": ["between", [today, end]]},
		fields=["employee", "relieving_date"],
	)
	counted = [row for row in approved if row.employee in staff]
	subcontract = [row for row in counted if staff[row.employee].get("employment_type") == SUBCONTRACT_TYPE]
	pending = frappe.get_all(
		"Employee Resignation",
		filters={"docstatus": 0, "status": "Pending", "relieving_date": [">=", today]},
		fields=["relieving_date"],
		order_by="relieving_date asc",
	)
	return {
		"by_day": tally([row.relieving_date for row in counted]),
		"subcontract_by_day": tally([row.relieving_date for row in subcontract]),
		"count": len(counted),
		"not_counted": len(approved) - len(counted),
		"last": str(max(row.relieving_date for row in counted)) if counted else None,
		"pending": len(pending),
		"pending_from": str(pending[0].relieving_date) if pending else None,
		"pending_to": str(pending[-1].relieving_date) if pending else None,
	}


def _arrivals(today: datetime.date, end: datetime.date) -> dict:
	"""Arrival and Deployment records: dated arrivals from today, and those that cannot be placed."""
	open_records = frappe.get_all(
		"Arrival and Deployment",
		filters={"status": ["in", ["Pending", "Arriving"]]},
		fields=["status", "arrival_date"],
	)
	arriving = [row.arrival_date for row in open_records if row.status == "Arriving" and row.arrival_date]
	dated = [day for day in arriving if today <= getdate(day) <= end]
	return {
		"by_day": tally(dated),
		"count": len(dated),
		"overdue": len([day for day in arriving if getdate(day) < today]),
		"no_date": len([row for row in open_records if not row.arrival_date]),
	}


def _subcontract_movement() -> dict:
	"""Subcontract joiners and leavers that ERPNext holds without a usable date."""
	onboarding = frappe.get_all(
		"Onboard Subcontract Employee",
		filters={"docstatus": 0, "employee": ["is", "not set"]},
		pluck="name",
	)
	requests = frappe.get_all("Subcontractor Exit", filters={"docstatus": 0}, pluck="name")
	people = 0
	if requests:
		people = frappe.db.count("Subcontractor Exit Items", {"parent": ["in", requests]})
	return {"onboarding": len(onboarding), "exit_requests": len(requests), "exit_people": people}


def _contract_dates(lines: list[dict], today: datetime.date, end: datetime.date) -> dict:
	"""Active contracts that reach their end date in the days shown, and those yet to start."""
	posts: dict[str, float] = {}
	for line in lines:
		if (line.get("item_type") or "Service") != "Items":
			posts[line["contract"]] = posts.get(line["contract"], 0) + flt(line.get("posts"))
	contracts = frappe.get_all(
		"Contracts",
		filters={"workflow_state": "Active"},
		fields=["name", "start_date", "end_date", "is_auto_renewal"],
	)
	return contract_dates(contracts, posts, today, end)


@frappe.whitelist()
def get_data() -> dict:
	"""Everything the Manpower Management page shows, in one read-only call."""
	_check_access()
	today = getdate(nowdate())
	start = get_first_day(add_months(today, -HISTORY_MONTHS))
	end = get_last_day(add_months(today, FORWARD_MONTHS))

	lines = _contract_lines()
	required = summarise_required(lines)
	projects = frappe.get_all("Contracts", filters={"workflow_state": "Active"}, pluck="project")
	projects = sorted({project for project in projects if project})

	reliever_fields = _fields_present("Employee", RELIEVER_FIELDS.values())
	employees = _employees(projects, reliever_fields)
	staff = {row.name: row for row in employees if row.status in STAFF_STATUSES}
	counts = {"total": len(staff), "active": 0, "vacation": 0, "not_returned": 0, "subcontract": 0}
	status_key = {"Active": "active", "Vacation": "vacation", "Not Returned from Leave": "not_returned"}
	for row in staff.values():
		counts[status_key[row.status]] += 1
		counts["subcontract"] += 1 if row.employment_type == SUBCONTRACT_TYPE else 0
	for key, fieldname in RELIEVER_FIELDS.items():
		recorded = fieldname in reliever_fields
		counts[key] = sum(cint(row.get(fieldname)) for row in staff.values()) if recorded else None
	counts["outside"] = frappe.db.count("Employee", {"status": ["in", list(STAFF_STATUSES)]}) - len(staff)

	exits = _exits(today, end, staff)
	arrivals = _arrivals(today, end)
	days = history_days(employees, start, today)
	days += forward_days(
		days[-1], today, end, arrivals["by_day"], exits["by_day"], exits["subcontract_by_day"]
	)

	for movement in (exits, arrivals):
		movement.pop("by_day")
		movement.pop("subcontract_by_day", None)
	return {
		"today": str(today),
		"start": str(start),
		"end": str(end),
		"today_index": (today - start).days,
		"rules": {"month_days": MONTH_DAYS, "days_off": DAYS_OFF, "leave_days": LEAVE_DAYS},
		"limits": {"low": SUBCONTRACT_LOW, "high": SUBCONTRACT_HIGH},
		"required": required["totals"],
		"projects": required["projects"],
		"staff": counts,
		"employee_records": len(employees),
		"overtime": _overtime(projects, today),
		"days": days,
		"exits": exits,
		"arrivals": arrivals,
		"subcontract": _subcontract_movement(),
		"contracts": _contract_dates(lines, today, end),
	}
