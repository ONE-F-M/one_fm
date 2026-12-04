# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Attendance Approval process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm import processa_rules

SCRIPTS = {
	"Calculate Attendance Approval Working Days": """# Working and off days of every attendance and overtime row. Every save runs recount() through
# the controller; in the map it runs before the record goes for review.
WORKING = ("Present", "Working", "Work From Home")
OFF = ("Day Off", "Client Day Off")


def recount(doc):
	use_hours = doc.attendance_based_on in ("Shift Hours", "Working Hours")
	for row in list(doc.get("attendance_details") or []) + list(doc.get("overtime_details") or []):
		working_days = off_days = 0
		for i in range(1, 32):
			val = row.get(f"day_{i}")
			if val in OFF:
				off_days += 1
			elif use_hours:
				if frappe.utils.flt(row.get(f"day_{i}_hour")) > 0:
					working_days += 1
			elif val in WORKING:
				working_days += 1
			elif val == "Half Day":
				working_days += 0.5
		row.working_days = working_days
		row.off_days = off_days


if bpmn_id:
	recount(doc)
	for row in list(doc.attendance_details) + list(doc.overtime_details):
		frappe.db.set_value(row.doctype, row.name, {"working_days": row.working_days, "off_days": row.off_days}, update_modified=False)
""",
	"Validate Attendance Approval Submission": """# Checks the record can go for review. Sets result["step_valid"]; on False the process reopens Draft.
result["step_valid"] = bool(doc.attendance_details)
if not result["step_valid"]:
	frappe.msgprint(
		frappe._("Attendance Details are empty. Select Attendance Record Based On and click Fetch Attendance Record before submitting for review."),
		title=frappe._("Cannot Submit for Review"),
		indicator="red",
	)
""",
	"Generate Attendance Approval Sales Invoice": '''# Builds the Sales Invoice(s) for an Approved Attendance Approval from its Contract.
# Runs when "Generate Sales Invoice" is clicked on the Approved task, as the user who clicked.
# Nothing is created unless every invoice passes the checks; the reason is shown and the task stays open.

# ---------------------------------------------------------------------------
# BILLING RULES (process owner): how each Contract Item rate type is billed.
#   actual_days    = working days on the attendance and overtime rows for the sale item
#   total_hours    = hours on the rows (attendance rows only in Shift Hours / Working Hours mode,
#                    overtime rows always)
#   required_days  = Planned Post Schedule rows for the item's posts in the month
#   count          = Contract Item count
# Return (qty, error). An error stops the whole invoice; qty 0 leaves the item out.
# ---------------------------------------------------------------------------
HOURS_MODES = ("Shift Hours", "Working Hours")

# True: refuse to invoice when the contract has an Hourly service item but the record was fetched
# in Attendance Status mode (then only overtime hours are counted for Hourly items).
# False keeps today's behaviour.
REQUIRE_HOURS_MODE_FOR_HOURLY = False


def billable_qty(rate_type, actual_days, total_hours, required_days, count, item_code):
	if rate_type == "Monthly":
		if required_days == 0:
			return 0, frappe._("Post Schedule missing for Operations Role associated with Contract Item {0}.").format(item_code)
		qty = (actual_days / required_days) * frappe.utils.flt(count)
		if qty > frappe.utils.flt(count):
			return 0, frappe._("Calculated Qty ({0}) for Item {1} exceeds the Contract Item Count ({2}).").format(
				round(qty, 4), item_code, count
			)
		return qty, None
	if rate_type == "Daily":
		return actual_days, None
	if rate_type == "Hourly":
		return total_hours, None
	return 0, None


# ---------------------------------------------------------------------------
# Data collection and invoice creation
# ---------------------------------------------------------------------------
MONTHS = {
	"January": 1, "February": 2, "March": 3, "April": 4, "May": 5, "June": 6,
	"July": 7, "August": 8, "September": 9, "October": 10, "November": 11, "December": 12,
}


def collect_actuals(aa):
	"""sale_item -> site -> {actual_days, total_hours}"""
	rows = list(aa.get("attendance_details") or []) + list(aa.get("overtime_details") or [])
	employees = list({r.employee for r in rows if r.employee})
	employee_sites = {}
	if employees:
		for e in frappe.get_all("Employee", filters={"name": ["in", employees]}, fields=["name", "site"]):
			employee_sites[e.name] = e.site

	data = {}

	def add(rows, use_hours):
		for row in rows:
			if not row.sale_item:
				continue
			site = row.get("site") or employee_sites.get(row.employee) or aa.site or ""
			bucket = data.setdefault(row.sale_item, {}).setdefault(site, {"actual_days": 0.0, "total_hours": 0.0})
			bucket["actual_days"] += frappe.utils.flt(row.working_days)
			if use_hours:
				bucket["total_hours"] += sum(frappe.utils.flt(row.get(f"day_{i}_hour")) for i in range(1, 32))

	add(aa.get("attendance_details") or [], aa.attendance_based_on in HOURS_MODES)
	add(aa.get("overtime_details") or [], True)
	return data


def build_items(aa, contract, actuals, start_date, end_date, scope_sites=None):
	"""Returns (items, error)."""
	items = []
	for c_item in contract.get("items"):
		if c_item.item_type != "Service":
			continue
		item_code = c_item.item_code
		roles = frappe.get_all("Operations Role", filters={"project": aa.project, "sale_item": item_code, "status": "Active"}, pluck="name")
		if not roles:
			continue
		posts = frappe.get_all("Operations Post", filters={"project": aa.project, "post_template": ["in", roles], "status": "Active"}, pluck="name")
		if not posts:
			continue
		ps_filters = {"project": aa.project, "post": ["in", posts], "date": ["between", [start_date, end_date]], "post_status": "Planned"}
		if scope_sites is not None:
			ps_filters["site"] = ["in", list(scope_sites)]
		required_days = len(frappe.get_all("Post Schedule", filters=ps_filters, pluck="name"))

		site_map = actuals.get(item_code, {})
		if scope_sites is not None:
			site_map = {s: v for s, v in site_map.items() if s in scope_sites}
		actual_days = sum(v["actual_days"] for v in site_map.values())
		total_hours = sum(v["total_hours"] for v in site_map.values())

		qty, error = billable_qty(c_item.rate_type, actual_days, total_hours, required_days, c_item.count, item_code)
		if error:
			return [], error
		if qty > 0:
			rate = c_item.rate or c_item.item_price
			items.append({
				"item_code": item_code,
				"item_name": item_code,
				"description": c_item.item_description or c_item.item_name or item_code,
				"qty": qty,
				"uom": c_item.uom,
				"rate": rate,
				"amount": qty * frappe.utils.flt(rate),
				"custom_contract": aa.contract,
				"custom_contract_item": c_item.name,
			})
	return items, None


def plan_invoices(aa):
	"""Returns (list of (site, items), contract, start_date, end_date, error). Creates nothing."""
	if aa.workflow_state != "Approved":
		return [], None, None, None, frappe._("Only Approved Attendance Approvals can be used to generate Sales Invoice.")
	if not aa.contract:
		return [], None, None, None, frappe._("Please link a Contract before generating Sales Invoice.")
	if not frappe.has_permission("Sales Invoice", "create"):
		return [], None, None, None, frappe._("You do not have permission to create a Sales Invoice.")

	contract = frappe.get_doc("Contracts", aa.contract)
	if REQUIRE_HOURS_MODE_FOR_HOURLY and aa.attendance_based_on not in HOURS_MODES and any(
		i.item_type == "Service" and i.rate_type == "Hourly" for i in contract.get("items")
	):
		return [], None, None, None, frappe._("Contract {0} has Hourly items. Fetch the attendance with Attendance Based On set to Shift Hours or Working Hours.").format(aa.contract)
	start_date = frappe.utils.getdate(f"{aa.year}-{MONTHS.get(aa.month):02d}-01")
	end_date = frappe.utils.get_last_day(start_date)

	existing = frappe.db.get_value("Sales Invoice", {"project": aa.project, "from_date": start_date, "to_date": end_date, "docstatus": ["<", 2]}, "name")
	if existing:
		return [], None, None, None, frappe._("Duplicate Invoice detected. Sales Invoice {0} already exists for this Project and Period.").format(
			f'<a href="/app/sales-invoice/{existing}">{existing}</a>'
		)

	actuals = collect_actuals(aa)
	mode = contract.create_sales_invoice_as or "Single Invoice"
	plan = []
	if mode == "Separate Invoice for Each Site":
		sites = set()
		for by_site in actuals.values():
			sites.update(by_site.keys())
		if aa.site:
			sites = {s for s in sites if s == aa.site}
		else:
			sites.discard("")
		if not sites:
			return [], None, None, None, frappe._("No site-specific attendance data found to generate separate invoices.")
		for site in sorted(sites):
			items, error = build_items(aa, contract, actuals, start_date, end_date, scope_sites={site})
			if error:
				return [], None, None, None, error
			if items:
				plan.append((site, items))
	else:
		items, error = build_items(aa, contract, actuals, start_date, end_date)
		if error:
			return [], None, None, None, error
		site = None
		if mode == "Single Invoice":
			project_sites = frappe.get_all("Operations Site", filters={"project": aa.project}, pluck="name")
			site = project_sites[0] if len(project_sites) == 1 else None
		if items:
			plan.append((site, items))

	if not plan:
		return [], None, None, None, frappe._("No billable items found to generate the Sales Invoice.")
	return plan, contract, start_date, end_date, None


def make_invoice(aa, contract, start_date, end_date, site, items):
	si = frappe.new_doc("Sales Invoice")
	si.customer = contract.client
	si.project = aa.project
	si.currency = contract.currency_ or "KWD"
	si.contracts = aa.contract
	si.custom_attendance_amendment = aa.name
	si.from_date = start_date
	si.to_date = end_date
	si.due_date = frappe.utils.add_to_date(frappe.utils.getdate(), days=1)
	if site:
		si.custom_site = site
	for row in items:
		si.append("items", row)
	si.set_missing_values()
	si.insert()
	return si.name


if bpmn_id:
	plan, contract, start_date, end_date, error = plan_invoices(doc)
	if error:
		result["invoice_created"] = False
		frappe.msgprint(error, title=frappe._("Sales Invoice not generated"), indicator="red")
	else:
		names = [make_invoice(doc, contract, start_date, end_date, site, items) for site, items in plan]
		result["invoice_created"] = True
		result["sales_invoices"] = ",".join(names)
		links = ", ".join(f'<a href="/app/sales-invoice/{n}">{n}</a>' for n in names)
		frappe.msgprint(frappe._("Sales Invoice Generated: {0}").format(links), indicator="green")
''',
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": "Attendance Approval",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	with patch("frappe.msgprint"):
		exec(SCRIPTS[script_name], namespace)
	return result


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


RULES = "Calculate Attendance Approval Working Days"


def recount(doc):
	namespace = {"frappe": frappe, "doc": frappe._dict(), "task_data": {}, "result": {}, "bpmn_id": ""}
	exec(SCRIPTS[RULES], namespace)
	namespace["recount"](doc)


def approval(based_on="Attendance Status", **days):
	doc = frappe.new_doc("Attendance Approval")
	doc.attendance_based_on = based_on
	doc.append("attendance_details", days)
	return doc


class TestCalculateWorkingDays(FrappeTestCase):
	def test_status_mode_counts_half_days_and_offs(self):
		doc = approval(day_1="Present", day_2="Half Day", day_3="Day Off", day_4="Absent", day_5="Work From Home")
		recount(doc)
		self.assertEqual(doc.attendance_details[0].working_days, 2.5)
		self.assertEqual(doc.attendance_details[0].off_days, 1)

	def test_hours_mode_counts_days_with_hours(self):
		doc = approval("Shift Hours", day_1="Present", day_1_hour="8", day_2="Day Off", day_3="Absent", day_3_hour="N/A", day_4="Present", day_4_hour="0")
		recount(doc)
		self.assertEqual(doc.attendance_details[0].working_days, 1)
		self.assertEqual(doc.attendance_details[0].off_days, 1)

	def test_controller_runs_the_site_rule(self):
		doc = approval(day_1="Present")
		with patch.object(processa_rules, "run_rule") as rule:
			from one_fm.one_fm.doctype.attendance_approval.attendance_approval import AttendanceApproval
			AttendanceApproval.recalculate_working_days(doc)
		rule.assert_called_once_with(RULES, "recount", doc)


class TestValidateAttendanceApprovalSubmission(FrappeTestCase):
	def test_empty_details_stop_the_submission(self):
		self.assertFalse(run("Validate Attendance Approval Submission", frappe.new_doc("Attendance Approval"))["step_valid"])

	def test_details_let_it_through(self):
		self.assertTrue(run("Validate Attendance Approval Submission", approval(day_1="Present"))["step_valid"])

	def test_controller_no_longer_blocks_pending_approval(self):
		from one_fm.one_fm.doctype.attendance_approval.attendance_approval import AttendanceApproval
		self.assertFalse(hasattr(AttendanceApproval, "validate_attendance_details_present"))


class TestSiteRulesHonourApprovals(FrappeTestCase):
	def make_script(self, name):
		frappe.get_doc(
			{
				"doctype": "Server Script",
				"name": name,
				"script_type": "API",
				"api_method": frappe.scrub(name),
				"script": 'def touch():\n\tfrappe.db.set_value("ToDo", "x", "status", "Open")\n',
			}
		).insert(ignore_if_duplicate=True)
		return name

	def test_unapproved_item_blocks_the_rule(self):
		script = self.make_script("Test Site Rules Unapproved")
		with self.assertRaises(frappe.ValidationError):
			processa_rules.site_rules(script)

	def test_approved_item_lets_the_rule_load(self):
		script = self.make_script("Test Site Rules Approved")
		request = frappe.get_doc(
			{
				"doctype": "Script Approval Request",
				"process_name": frappe.db.get_value("BPMN Process Model", {}, "process_name"),
				"script_task": "test_task",
				"server_script": script,
			}
		).insert()
		request.db_set("status", "Approved")
		self.assertIn("touch", processa_rules.site_rules(script))


INVOICE = "Generate Attendance Approval Sales Invoice"


def invoice_rules(**overrides):
	namespace = {"frappe": frappe, "doc": frappe._dict(), "task_data": {}, "result": {}, "bpmn_id": ""}
	exec(SCRIPTS[INVOICE], namespace)
	namespace.update(overrides)
	return namespace


def approved(**kwargs):
	return frappe._dict(
		{
			"name": "AA-TEST",
			"workflow_state": "Approved",
			"contract": "CON-TEST",
			"project": "PRJ",
			"year": 2026,
			"month": "June",
			"attendance_based_on": "Attendance Status",
			"site": None,
			**kwargs,
		}
	)


def contract(mode="Single Invoice", items=None):
	return frappe._dict({"items": items or [], "create_sales_invoice_as": mode, "client": "C", "currency_": "KWD"})


class TestGenerateSalesInvoiceRules(FrappeTestCase):
	def test_quantity_per_rate_type(self):
		qty = invoice_rules()["billable_qty"]
		self.assertEqual(qty("Monthly", 15, 0, 30, 4, "X"), (2.0, None))
		self.assertEqual(qty("Daily", 10, 99, 30, 4, "X"), (10, None))
		self.assertEqual(qty("Hourly", 10, 96, 30, 4, "X"), (96, None))
		self.assertEqual(qty("Lump Sum", 10, 96, 30, 4, "X"), (0, None))

	def test_monthly_needs_post_schedule_and_stays_within_count(self):
		qty = invoice_rules()["billable_qty"]
		self.assertIn("Post Schedule missing", qty("Monthly", 15, 0, 0, 4, "X")[1])
		self.assertIn("exceeds the Contract Item Count", qty("Monthly", 40, 0, 30, 4, "X")[1])


class TestGenerateSalesInvoicePlan(FrappeTestCase):
	def plan(self, aa, con=None, existing=None, **overrides):
		rules = invoice_rules(**overrides)
		with patch.object(frappe, "has_permission", return_value=True), patch.object(
			frappe, "get_doc", return_value=con or contract()
		), patch.object(frappe.db, "get_value", return_value=existing):
			return rules["plan_invoices"](aa)

	def test_not_approved_or_no_contract_is_refused(self):
		self.assertIn("Only Approved", self.plan(approved(workflow_state="Draft"))[-1])
		self.assertIn("link a Contract", self.plan(approved(contract=None))[-1])

	def test_duplicate_period_is_refused(self):
		self.assertIn("Duplicate Invoice", self.plan(approved(), existing="SINV-1")[-1])

	def test_hourly_needs_hours_mode_when_flag_is_on(self):
		con = contract(items=[frappe._dict(item_type="Service", rate_type="Hourly")])
		self.assertIn("Hourly items", self.plan(approved(), con, REQUIRE_HOURS_MODE_FOR_HOURLY=True)[-1])

	def test_separate_mode_plans_one_invoice_per_site(self):
		actuals = {"ITEM": {"S1": {}, "S2": {}, "": {}}}
		plan = self.plan(
			approved(),
			contract("Separate Invoice for Each Site"),
			collect_actuals=lambda aa: actuals,
			build_items=lambda *args, **kwargs: ([{"item_code": "ITEM"}], None),
		)
		self.assertIsNone(plan[-1])
		self.assertEqual([site for site, _items in plan[0]], ["S1", "S2"])

	def test_error_creates_nothing(self):
		with patch.object(frappe, "new_doc") as new_doc:
			result = run(INVOICE, approved(workflow_state="Draft"))
		self.assertFalse(result["invoice_created"])
		new_doc.assert_not_called()
