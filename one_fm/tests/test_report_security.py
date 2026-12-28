"""Report roles and report queries."""

from pathlib import Path

import frappe
from frappe.desk.query_report import get_report_doc, run
from frappe.modules.import_file import import_file_by_path
from frappe.tests.utils import FrappeTestCase

from one_fm.accommodation.report.accommodation_checkin_checkout_report import (
	accommodation_checkin_checkout_report as checkin_report,
)
from one_fm.accommodation.report.accommodation_nationalities import (
	accommodation_nationalities as nationalities_report,
)
from one_fm.one_fm.report.employee_indemnity_summary import employee_indemnity_summary as indemnity_report
from one_fm.hiring.report.erf_report.erf_report import get_joined_count
from one_fm.one_fm.report.operations_monthly_attendance_sheet import (
	operations_monthly_attendance_sheet as monthly_sheet,
)
from one_fm.one_fm.report.payroll_report import payroll_report
from one_fm.one_fm.report.post_attendance_sheet import post_attendance_sheet
from one_fm.one_fm.report.proof_of_work import proof_of_work
from one_fm.one_fm.report.roster_employee import roster_employee
from one_fm.one_fm.report.roster_post import roster_post
from one_fm.purchase.report.item_reservation_stock_balance import (
	item_reservation_stock_balance as reservation_report,
)
from one_fm.patches.v15_0 import remove_employee_role_from_reports as patch_roles
from one_fm.tests.test_api_lookup_security import QUOTE, _seed, _user

VIEWER = "report-viewer@example.com"
OUTSIDER = "report-outsider@example.com"
ALL_ROLES = "report-all-roles@example.com"
EMPLOYEE = "report-employee@example.com"
NOBODY = "report-nobody@example.com"

# fails on import, so it cannot run
UNRUNNABLE = {"issue_type.py"}

REWRITTEN = [
	"Accommodation Checkin Checkout Report",
	"Accommodation List",
	"Accommodation Meter Reading Report",
	"Accommodation Nationalities",
	"Annual Leave Tracker",
	"Applicant Lead Report",
	"Attendance Status per Supervisor",
	"Bed Space Detailed Report",
	"Bug Fix Prompt Counts",
	"Daily Roster Projection View",
	"Duplicate Attendance",
	"ERF Report",
	"Employee Annual Leave Calculation",
	"Employee Indemnity Summary",
	"Employees Not Using App",
	"Head Hunt Count",
	"Item Reservation Stock Balance",
	"Job Applicant Report",
	"Job Applicant Score",
	"Justification Report",
	"Monthly Consumption Report",
	"Operations Monthly Attendance Sheet",
	"Payroll Report",
	"Post Attendance Sheet",
	"Proof of Work",
	"Purchase Request",
	"Purchase Tracker",
	"Quotation Comparison Sheet Report",
	"Request for Material Report",
	"Request for Purchase Report",
	"Request for Supplier Quotation",
	"Roster Employee",
	"Roster Post",
	"Roster Projection View",
	"Shift-Area-Post Details",
	"Summary Attendance Report",
	"Supplier Purchase Order",
	"Uniform Details",
	"Uniform Expiry Report",
	"Uniform Issued Report",
	"Units List Report",
]

HELPERS = [
	payroll_report.get_attendance_years,
	proof_of_work.get_attendance_years,
	monthly_sheet.get_attendance_years,
	post_attendance_sheet.get_attendance_years,
	roster_post.get_years,
	roster_post.get_operations_roles_not_filled,
	roster_employee.get_years,
	roster_employee.get_employees_not_rostered,
]


class TestReportRoles(FrappeTestCase):
	def test_report_files_do_not_grant_employee(self):
		for report, roles in patch_roles.REPORT_ROLES.items():
			with self.subTest(report=report):
				module = frappe.db.get_value("Report", report, "module")
				path = frappe.get_module_path(module, "report", frappe.scrub(report), f"{frappe.scrub(report)}.json")
				granted = {row["role"] for row in frappe.get_file_json(path)["roles"]}
				self.assertFalse(granted & set(roles))

	def test_patch_clears_custom_roles(self):
		custom = frappe.db.get_value("Custom Role", {"report": "Issue Type"}) or _seed(
			"Custom Role", "Issue Type Roles", report="Issue Type"
		)
		for role in ("Employee", "Support Team"):
			_seed("Has Role", f"Report {role}", parent=custom, parenttype="Custom Role", role=role)
		patch_roles.execute()
		left = frappe.get_all("Has Role", {"parent": custom, "parenttype": "Custom Role"}, pluck="role")
		self.assertNotIn("Employee", left)
		self.assertIn("Support Team", left)


class TestReportAccess(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		roles = frappe.get_all("Has Role", {"parenttype": "Report", "parent": ["in", REWRITTEN]}, pluck="role")
		_user(ALL_ROLES, sorted(set(roles) | {"System Manager"}))
		_user(EMPLOYEE, ["Employee"])
		_user(NOBODY, [])
		# apply the report files and the patch, as migrate does on deploy
		for report in patch_roles.REPORT_ROLES:
			module = frappe.db.get_value("Report", report, "module")
			folder = frappe.scrub(report)
			import_file_by_path(frappe.get_module_path(module, "report", folder, f"{folder}.json"))
		patch_roles.execute()

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_a_user_with_the_roles_may_open_every_rewritten_report(self):
		frappe.set_user(ALL_ROLES)
		for report in REWRITTEN:
			with self.subTest(report=report):
				self.assertEqual(get_report_doc(report).name, report)

	def test_a_user_without_access_cannot_run_any_rewritten_report(self):
		frappe.set_user(NOBODY)
		for report in REWRITTEN:
			with self.subTest(report=report):
				self.assertRaises(frappe.PermissionError, run, report)

	def test_employee_cannot_run_the_reports_it_was_removed_from(self):
		frappe.set_user(EMPLOYEE)
		for report in patch_roles.REPORT_ROLES:
			if not frappe.db.exists("Report", {"name": report, "disabled": 0}):
				continue
			with self.subTest(report=report):
				self.assertRaises(frappe.PermissionError, run, report)


class TestReportQueries(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		_user(VIEWER, ["System Manager", "HR Manager", "HR User", "Payroll Operator", "Operations Manager"])
		_user(OUTSIDER, [])

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_no_report_builds_query_text(self):
		app = Path(frappe.get_app_path("one_fm"))
		found = [
			str(path.relative_to(app))
			for path in app.glob("**/report/*/*.py")
			if path.name not in UNRUNNABLE
			and not path.name.startswith("test_")
			and "db.sql" in path.read_text()
		]
		self.assertEqual(found, [])

	def test_report_helpers_allow_a_user_with_access(self):
		frappe.set_user(VIEWER)
		for helper in HELPERS:
			with self.subTest(helper=f"{helper.__module__}.{helper.__name__}"):
				helper()

	def test_report_helpers_refuse_a_user_without_access(self):
		frappe.set_user(OUTSIDER)
		for helper in HELPERS:
			with self.subTest(helper=f"{helper.__module__}.{helper.__name__}"):
				self.assertRaises(frappe.PermissionError, helper)

	def test_indemnity_filter_is_treated_as_a_value(self):
		_seed("Employee Indemnity", "Indemnity", department="Real", transaction_date="2025-01-05")
		filters = frappe._dict(from_date="2025-01-01", to_date="2025-01-31", department="Real")
		self.assertEqual(len(indemnity_report.get_data(filters)), 1)
		filters.department = QUOTE
		self.assertEqual(indemnity_report.get_data(filters), [])

	def test_accommodation_filters_are_treated_as_values(self):
		injected = "x' OR '1'='1"
		_seed("Bed", "Bed", accommodation="Real")
		_seed("Accommodation Checkin Checkout", "Checkin", type="IN", bed="Real")
		self.assertTrue(nationalities_report.get_data(frappe._dict(accommodation="Real")))
		self.assertEqual(nationalities_report.get_data(frappe._dict(accommodation=injected)), [])
		self.assertTrue(checkin_report.get_data(frappe._dict(bed="Real")))
		self.assertEqual(checkin_report.get_data(frappe._dict(bed=injected)), [])

	def test_post_attendance_sheet_refuses_an_unknown_group_by(self):
		self.assertRaises(
			frappe.ValidationError,
			post_attendance_sheet.get_employee_details,
			"name ASC, (select 1)",
			"Any Company",
		)

	def test_erf_without_a_code_has_nobody_joined(self):
		self.assertEqual(get_joined_count(None), 0)
		self.assertEqual(get_joined_count(""), 0)

	def test_reservation_stock_balance(self):
		item = _seed("Item", "Stock", item_name="Stock", item_group="Stock", stock_uom="Nos")
		for warehouse, qty in (("A", 10), ("B", 4)):
			_seed(
				"Stock Ledger Entry", warehouse, item_code=item, warehouse=warehouse, company="Stock Co",
				posting_date="2025-01-05", posting_datetime="2025-01-05 10:00:00", actual_qty=qty,
				qty_after_transaction=qty, stock_value_difference=qty, docstatus=1, voucher_type="Stock Entry",
			)
		_seed(
			"Item Reservation", "Reservation", item_code=item, qty=3, from_date="2025-01-10",
			to_date="2025-03-01", status="Active", docstatus=1,
		)
		_seed("Item Reorder", "Reorder", parent=item, parenttype="Item", warehouse="B", warehouse_reorder_level=2)
		filters = {"company": "Stock Co", "from_date": "2025-01-01", "to_date": "2025-01-31", "item_code": item}
		columns, data = reservation_report.execute(filters)

		self.assertEqual([(row.warehouse, row.bal_qty) for row in data], [("A", 10), ("B", 4)])
		self.assertEqual([row.get("reserved_qty") for row in data], [3, None])
		self.assertEqual([row.reorder_level for row in data], [0, 2])
		self.assertIn("reserved_qty", [column["fieldname"] for column in columns])
		self.assertEqual(reservation_report.execute(dict(filters, item_code=QUOTE))[1], [])
		self.assertEqual(reservation_report.execute(dict(filters, warehouse_type="x' OR '1'='1", item_code=None))[1], [])
		self.assertRaises(frappe.ValidationError, reservation_report.execute, dict(filters, to_date=None))
