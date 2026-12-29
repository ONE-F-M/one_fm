# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""The Manpower Management page: its rules, its access check and its one read."""

import datetime
import json
import pathlib
import re
import subprocess

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate

from one_fm.one_fm.page.manpower_management import manpower_management as page

PAGE_DIR = pathlib.Path(__file__).parent
TODAY = datetime.date(2026, 12, 24)


def day(text):
	return datetime.date.fromisoformat(text)


def employee(status, joined, relieved=None, employment_type="Full-time"):
	return {
		"status": status,
		"employment_type": employment_type,
		"date_of_joining": day(joined) if joined else None,
		"relieving_date": day(relieved) if relieved else None,
	}


class TestRequirement(FrappeTestCase):
	"""Working posts, day-off relief and leave relief, as in the Total Manpower Required report."""

	def need(self, **line):
		return page.line_requirement({"posts": 13, "service_type": "Post Schedule", **line})

	def test_days_are_read_from_the_item_code(self):
		self.assertEqual(page.item_days("SRV-SEC-30DY-12H"), 30)
		self.assertEqual(page.item_days("SRV-CLN-26DY-8H"), 26)
		self.assertIsNone(page.item_days("SRV-SEC-12H"))
		self.assertIsNone(page.item_days(None))

	def test_a_post_open_every_day_needs_day_off_and_leave_relief(self):
		# 13 posts for 30 days, one person works 26: 13 x 4 / 26 = 2; leave (13 + 2) x 30 / 282
		self.assertEqual(self.need(off_type="Full Month"), {"posts": 13.0, "day_off": 2.0, "leave": 1.5957})

	def test_a_manpower_line_needs_no_day_off_relief(self):
		need = self.need(off_type="Full Month", service_type="Manpower")
		self.assertEqual(need, {"posts": 13.0, "day_off": 0.0, "leave": 1.383})

	def test_days_off_in_the_contract_shorten_the_cover(self):
		weekly = self.need(off_type="Days Off", days_off_category="Weekly", no_of_days_off=1)
		self.assertEqual(weekly["day_off"], 0.0)  # 30 - 4 = 26 days covered
		monthly = self.need(off_type="Days Off", days_off_category="Monthly", no_of_days_off=2)
		self.assertEqual(monthly, {"posts": 13.0, "day_off": 1.0, "leave": 1.4894})  # 28 days covered
		self.assertEqual(
			self.need(off_type="Days Off", days_off_category="Weekly", no_of_days_off=0)["day_off"], 2.0
		)

	def test_a_line_with_no_off_type_reads_its_item_code(self):
		self.assertEqual(self.need(item_code="SRV-SEC-30DY-12H")["day_off"], 2.0)
		self.assertEqual(self.need(item_code="SRV-SEC-26DY-12H")["day_off"], 0.0)
		self.assertEqual(self.need(item_code="SRV-SEC")["day_off"], 2.0)  # nothing says otherwise: 30 days

	def test_lines_add_up_by_project_and_items_are_left_out(self):
		lines = [
			{
				"contract": "C-1",
				"project": "Small",
				"posts": 2,
				"off_type": "Full Month",
				"item_type": "Service",
			},
			{"contract": "C-2", "project": "Large", "posts": 13, "off_type": "Full Month", "item_type": None},
			{
				"contract": "C-2",
				"project": "Large",
				"posts": 26,
				"off_type": "Full Month",
				"service_type": "Manpower",
			},
			{
				"contract": "C-2",
				"project": "Large",
				"posts": 500,
				"off_type": "Full Month",
				"item_type": "Items",
			},
		]
		summary = page.summarise_required(lines)
		self.assertEqual([row["project"] for row in summary["projects"]], ["Large", "Small"])
		self.assertEqual(
			summary["projects"][0],
			{
				"project": "Large",
				"lines": 2,
				"posts": 39.0,
				"day_off": 2.0,
				"leave": 4.3617,
				"total": 45.3617,
			},
		)
		totals = summary["totals"]
		self.assertEqual((totals["contracts"], totals["lines"], totals["relief_lines"]), (2, 3, 2))
		self.assertEqual((totals["posts"], totals["day_off"], totals["leave"]), (41.0, 2.3077, 4.6072))
		self.assertEqual(totals["total"], 47.9149)


class TestStaffHistory(FrappeTestCase):
	"""Past days are rebuilt from joining and relieving dates."""

	def test_who_is_counted_and_until_when(self):
		self.assertEqual(page.presence(employee("Active", "2020-01-01"), TODAY), (day("2020-01-01"), None))
		self.assertEqual(page.presence(employee("Vacation", None), TODAY), (TODAY, None))
		# a joining date still to come: the person is already staff, so they count from today
		self.assertEqual(page.presence(employee("Active", "2027-01-10"), TODAY), (TODAY, None))
		left = employee("Left", "2021-01-01", "2026-12-15")
		self.assertEqual(page.presence(left, TODAY), (day("2021-01-01"), day("2026-12-14")))
		for nobody in (
			employee("Left", "2021-01-01"),  # no relieving date
			employee("Left", "2026-12-01", "2026-11-30"),  # relieved before joining
			employee("Left", "2021-01-01", "2027-01-05"),  # relieving date still to come
			employee("Court Case", "2020-01-01"),
			employee("Absconding", "2020-01-01", "2026-12-10"),
		):
			self.assertIsNone(page.presence(nobody, TODAY))

	def test_each_day_holds_staff_subcontract_staff_arriving_and_exiting(self):
		employees = [
			employee("Active", "2020-01-01"),
			employee("Active", "2026-12-10"),
			employee("Left", "2021-01-01", "2026-12-15"),
			employee("Left", "2021-01-01", "2026-12-01"),  # left on the first day shown
			employee("Left", "2021-01-01", "2026-11-20"),  # left before the days shown
			employee("Court Case", "2020-01-01"),
			employee("Vacation", "2026-12-05", employment_type="Subcontractor"),
			employee("Left", "2026-12-03", "2026-12-20", employment_type="Subcontractor"),
			employee("Not Returned from Leave", "2027-01-10"),
		]
		days = page.history_days(employees, day("2026-12-01"), TODAY)
		self.assertEqual(len(days), 24)
		changes = {index + 1: row for index, row in enumerate(days) if row[2] or row[3]}
		self.assertEqual(
			changes,
			{
				1: [2, 0, 0, 1],
				3: [3, 1, 1, 0],
				5: [4, 2, 1, 0],
				10: [5, 2, 1, 0],
				15: [4, 2, 0, 1],
				20: [3, 1, 0, 1],
				24: [4, 1, 1, 0],
			},
		)
		self.assertEqual(days[1], [2, 0, 0, 0])  # a day with no change keeps the count
		self.assertEqual(page.history_days([], day("2026-12-01"), TODAY), [[0, 0, 0, 0]] * 24)

	def test_coming_days_move_only_with_dated_arrivals_and_approved_exits(self):
		arrivals = page.tally(["2026-12-26", day("2026-12-26")])
		exits = page.tally(["2026-12-25", "2026-12-27"])
		subcontract_exits = page.tally(["2026-12-27"])
		self.assertEqual(arrivals, {day("2026-12-26"): 2})
		days = page.forward_days([4, 1, 1, 0], TODAY, day("2026-12-28"), arrivals, exits, subcontract_exits)
		self.assertEqual(days, [[3, 1, 0, 1], [5, 1, 2, 0], [4, 0, 0, 1], [4, 0, 0, 0]])

	def test_a_move_dated_today_shows_on_the_next_day(self):
		# today's count is read from the records as they stand
		today_only = page.tally([TODAY, TODAY])
		days = page.forward_days([4, 1, 0, 0], TODAY, day("2026-12-26"), today_only, page.tally([TODAY]), {})
		self.assertEqual(days, [[5, 1, 2, 1], [5, 1, 0, 0]])


class TestContractDates(FrappeTestCase):
	def test_contracts_ending_in_the_days_shown_are_told_from_those_already_past(self):
		contracts = [
			{
				"name": "C-1",
				"start_date": day("2024-01-01"),
				"end_date": day("2027-01-31"),
				"is_auto_renewal": 1,
			},
			{
				"name": "C-2",
				"start_date": day("2024-01-01"),
				"end_date": day("2027-03-31"),
				"is_auto_renewal": 0,
			},
			{
				"name": "C-3",
				"start_date": day("2024-01-01"),
				"end_date": day("2025-02-28"),
				"is_auto_renewal": 1,
			},
			{
				"name": "C-4",
				"start_date": day("2027-01-01"),
				"end_date": day("2027-12-31"),
				"is_auto_renewal": 0,
			},
			{"name": "C-5", "start_date": None, "end_date": None, "is_auto_renewal": 0},
			{"name": "C-6", "start_date": day("2024-01-01"), "end_date": TODAY, "is_auto_renewal": 0},
		]
		posts = {"C-1": 10, "C-2": 20, "C-3": 1, "C-4": 52, "C-6": 3}
		self.assertEqual(
			page.contract_dates(contracts, posts, TODAY, day("2027-03-31")),
			{
				"ending": 3,
				"ending_auto": 1,
				"ending_auto_posts": 10.0,
				"ending_other_posts": 23.0,
				"past_end": 1,
				"starting_later": 1,
				"starting_later_posts": 52.0,
			},
		)


class TestContractLines(FrappeTestCase):
	def test_the_contract_lines_query_runs(self):
		if not frappe.get_meta("Contracts").has_field("workflow_state"):
			self.skipTest("Contracts does not carry a workflow state on this site")
		for line in page._contract_lines():
			self.assertIn("posts", line)


class TestPage(FrappeTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")

	def test_the_node_self_check_passes(self):
		check = PAGE_DIR / "test_page_rules.js"
		try:
			result = subprocess.run(["node", str(check)], capture_output=True, text=True, timeout=60)
		except FileNotFoundError:
			self.skipTest("node is not available on this machine")
		self.assertEqual(result.returncode, 0, f"{result.stdout}\n{result.stderr}")

	def test_the_page_definition_matches_the_code(self):
		definition = json.loads((PAGE_DIR / "manpower_management.json").read_text())
		self.assertEqual((definition["name"], definition["page_name"]), (page.PAGE, page.PAGE))
		self.assertEqual(definition["standard"], "Yes")
		self.assertIn("System Manager", [row["role"] for row in definition["roles"]])
		script = (PAGE_DIR / "manpower_management.js").read_text()
		self.assertIn(f'frappe.pages["{page.PAGE}"].on_page_load', script)
		method = re.search(r'const MM_API = "([\w.]+)";', script).group(1)
		self.assertIs(frappe.get_attr(method), page.get_data)
		self.assertIn(page.get_data, frappe.whitelisted)

	def test_the_page_reads_and_never_writes(self):
		source = (PAGE_DIR / "manpower_management.py").read_text()
		for call in (
			"frappe.db.sql",
			"frappe.db.set_value",
			".insert(",
			".save(",
			".submit(",
			"frappe.db.commit",
		):
			self.assertNotIn(call, source)

	def test_a_user_without_the_page_roles_is_refused(self):
		if not frappe.db.exists("Page", page.PAGE):
			self.skipTest("the page has not been synced to this site")
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			page.get_data()

	def test_one_read_returns_a_row_for_every_day(self):
		needs = {
			"Contracts": ("workflow_state", "project"),
			"Employee": ("project", "employment_type", "relieving_date"),
			"Page": (),
		}
		for doctype, fields in needs.items():
			meta = frappe.get_meta(doctype)
			if not all(meta.has_field(fieldname) for fieldname in fields):
				self.skipTest(f"{doctype} does not carry the fields the page reads on this site")
		if not frappe.db.exists("Page", page.PAGE):
			self.skipTest("the page has not been synced to this site")

		data = page.get_data()
		start, today, end = (getdate(data[key]) for key in ("start", "today", "end"))
		self.assertEqual(start.day, 1)
		self.assertEqual(len(data["days"]), (end - start).days + 1)
		self.assertEqual(data["today_index"], (today - start).days)
		# the rebuilt history ends on today's own count
		staff = data["staff"]
		self.assertEqual(data["days"][data["today_index"]][:2], [staff["total"], staff["subcontract"]])
		self.assertEqual(staff["total"], staff["active"] + staff["vacation"] + staff["not_returned"])
		by_project = sum(row["total"] for row in data["projects"])
		self.assertAlmostEqual(data["required"]["total"], by_project, places=2)
		json.dumps(data)  # everything can be sent to the browser as it is
