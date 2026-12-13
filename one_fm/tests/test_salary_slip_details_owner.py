import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.api.v1.salary_slip import salary_slip_details
from one_fm.one_fm.doctype.employee_resignation.test_employee_resignation_api import _make_user

ALLOWED_KEYS = {
	"name",
	"employee",
	"employee_name",
	"start_date",
	"end_date",
	"posting_date",
	"status",
	"currency",
	"gross_pay",
	"total_deduction",
	"net_pay",
	"earnings",
	"deductions",
}


def _make_employee(suffix, user_id):
	# Inserts only the columns the check reads, so no Company or payroll setup is needed.
	name = f"TEST-SLIP-EMP-{suffix}"
	if not frappe.db.exists("Employee", name):
		now = frappe.utils.now()
		frappe.qb.into("Employee").columns(
			"name", "creation", "modified", "modified_by", "owner", "docstatus",
			"employee_name", "first_name", "status", "user_id",
		).insert(
			name, now, now, "Administrator", "Administrator", 0,
			f"Test Employee {suffix}", "Test", "Active", user_id,
		).run()
	return name


def _make_slip(employee, employee_name):
	slip = frappe.get_doc({
		"doctype": "Salary Slip",
		"employee": employee,
		"employee_name": employee_name,
		"start_date": "2024-01-01",
		"end_date": "2024-01-31",
		"posting_date": "2024-01-31",
		"status": "Draft",
		"currency": "KWD",
		"gross_pay": 1000,
		"total_deduction": 100,
		"net_pay": 900,
	})
	slip.name = f"TEST-SLIP-OWNER-{employee}"
	slip.db_insert()
	return slip.name


class TestSalarySlipDetailsOwner(FrappeTestCase):
	def setUp(self):
		frappe.local.response = frappe._dict()
		self.user_a = _make_user("test-slip-owner-a@example.com", "Slip A")
		self.user_b = _make_user("test-slip-owner-b@example.com", "Slip B")
		self.user_hr = _make_user("test-slip-owner-hr@example.com", "Slip HR")
		for name in (self.user_a, self.user_b):
			frappe.get_doc("User", name).add_roles("Employee")
		frappe.get_doc("User", self.user_hr).add_roles("HR User")
		self.employee_a = _make_employee("SlipA", self.user_a)
		self.employee_b = _make_employee("SlipB", self.user_b)
		self.slip_a = _make_slip(self.employee_a, "Test Employee SlipA")
		self.slip_b = _make_slip(self.employee_b, "Test Employee SlipB")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.response = frappe._dict()
		for slip in (self.slip_a, self.slip_b):
			frappe.db.delete("Salary Slip", {"name": slip})
		for employee in (self.employee_a, self.employee_b):
			frappe.db.delete("Employee", {"name": employee})

	def call_as(self, user, slip_id):
		frappe.local.response = frappe._dict()
		with self.set_user(user):
			salary_slip_details(slip_id)
		return frappe.local.response

	def test_own_slip_is_returned(self):
		res = self.call_as(self.user_a, self.slip_a)
		self.assertEqual(res.get("http_status_code"), 200, msg=dict(res))
		self.assertEqual(res["data"]["name"], self.slip_a)
		self.assertEqual(res["data"]["employee"], self.employee_a)

	def test_other_employees_slip_is_refused(self):
		res = self.call_as(self.user_a, self.slip_b)
		self.assertEqual(res.get("http_status_code"), 403)
		self.assertNotIn("data", res)
		self.assertEqual(res.get("error_code"), "NOT_OWN_EMPLOYEE")

	def test_hr_user_can_read_any_slip(self):
		res = self.call_as(self.user_hr, self.slip_b)
		self.assertEqual(res.get("http_status_code"), 200)
		self.assertEqual(res["data"]["name"], self.slip_b)

	def test_unknown_slip_is_404(self):
		res = self.call_as(self.user_a, "TEST-SLIP-DOES-NOT-EXIST")
		self.assertEqual(res.get("http_status_code"), 404)
		self.assertNotIn("data", res)

	def test_missing_id_is_400(self):
		for missing in (None, ""):
			res = self.call_as(self.user_a, missing)
			self.assertEqual(res.get("http_status_code"), 400)

	def test_only_allowed_fields_are_returned(self):
		res = self.call_as(self.user_a, self.slip_a)
		self.assertEqual(set(res["data"].keys()), ALLOWED_KEYS)

	def test_method_is_not_guest_accessible(self):
		with self.set_user("Guest"):
			self.assertRaises(frappe.PermissionError, frappe.is_whitelisted, salary_slip_details)

	def test_v2_and_mobile_details_refuse_other_employees_slip(self):
		for path in ("one_fm.api.v2.salary_slip.salary_slip_details", "one_fm.api.mobile.salary_slip.salary_slip_details"):
			frappe.local.response = frappe._dict()
			with self.set_user(self.user_a):
				returned = frappe.get_attr(path)(self.slip_b)
			self.assertIsNone(returned, msg=path)
			self.assertEqual(frappe.local.response.get("http_status_code"), 403, msg=path)
			self.assertNotIn("data", frappe.local.response, msg=path)

	def test_mobile_list_does_not_return_other_employees_slips(self):
		frappe.local.response = frappe._dict()
		with self.set_user(self.user_a):
			returned = frappe.get_attr("one_fm.api.mobile.salary_slip.get_salary_slip_list")(self.employee_b)
		self.assertNotIn(self.slip_b, frappe.as_json([returned, frappe.local.response]))
