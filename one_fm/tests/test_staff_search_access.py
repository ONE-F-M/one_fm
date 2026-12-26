import frappe
from frappe.tests.utils import FrappeTestCase

STAFF_SEARCH_ROUTES = (
	"one_fm.one_fm.page.roster.roster.search_staff",
	"one_fm.api.v1.flutter.roster.search_staff",
	"one_fm.api.v2.flutter.roster.search_staff",
)


class TestStaffSearchAccess(FrappeTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")

	def test_guest_is_refused(self):
		frappe.set_user("Guest")
		for path in STAFF_SEARCH_ROUTES:
			with self.subTest(path=path):
				with self.assertRaises(frappe.PermissionError):
					frappe.is_whitelisted(frappe.get_attr(path))

	def test_logged_in_user_can_call_it(self):
		for path in STAFF_SEARCH_ROUTES:
			with self.subTest(path=path):
				frappe.is_whitelisted(frappe.get_attr(path))

	def test_search_finds_a_matching_employee(self):
		employee = self._employee_with_user()
		for path in STAFF_SEARCH_ROUTES:
			with self.subTest(path=path):
				found = frappe.get_attr(path)("employee_id", employee.employee_id)
				self.assertIn(employee.name, [row.name for row in found])

	def test_quotes_in_the_search_text_are_plain_text(self):
		for path in STAFF_SEARCH_ROUTES:
			for text in ('no-such-id"', "no-such-id'"):
				with self.subTest(path=path, text=text):
					self.assertEqual(len(frappe.get_attr(path)("employee_id", text)), 0)

	def _employee_with_user(self):
		employees = frappe.get_all(
			"Employee",
			filters={"user_id": ["is", "set"], "employee_id": ["is", "set"]},
			fields=["name", "employee_id"],
			limit=1,
		)
		if not employees:
			self.skipTest("No employee with a user on this site")
		return employees[0]
