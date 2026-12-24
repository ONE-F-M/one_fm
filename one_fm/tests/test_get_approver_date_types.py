"""get_approver must accept every date form its callers pass (HD 1996945, WI-006424).

get_approver is whitelisted, so Frappe validates its type hints on every call made during a
request or a test, server code included. The "Set Reports To and fill weekly plans from ToDos"
Server Script passes getdate(doc.creation), a datetime.date, and the date: str | bool hint made
every new Employee Weekly Action halt its BPMN instance.
"""

import datetime

import frappe
from frappe.exceptions import FrappeTypeError
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate, now_datetime, today

from one_fm.utils import get_approver, get_approver_user


def _make_employee(employee_name, reports_to=None, user_id=None):
	"""Insert a bare Employee row, skipping the Employee controller and its side effects."""
	name = f"TEST-APPROVER-{frappe.generate_hash(length=6)}"
	now = frappe.utils.now()
	company = frappe.db.get_value("Company", {}, "name")
	frappe.qb.into("Employee").columns(
		"name",
		"creation",
		"modified",
		"modified_by",
		"owner",
		"docstatus",
		"employee_name",
		"first_name",
		"status",
		"company",
		"reports_to",
		"user_id",
	).insert(
		name,
		now,
		now,
		"Administrator",
		"Administrator",
		0,
		employee_name,
		employee_name,
		"Active",
		company,
		reports_to,
		user_id,
	).run()
	return name


class TestGetApproverDateTypes(FrappeTestCase):
	def setUp(self):
		self.manager_user = f"test-approver-{frappe.generate_hash(length=6)}@example.com"
		frappe.get_doc(
			{
				"doctype": "User",
				"email": self.manager_user,
				"first_name": "Approver",
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)
		self.manager = _make_employee("Approver Manager", user_id=self.manager_user)
		self.employee = _make_employee("Approver Staff", reports_to=self.manager)

	def test_type_validation_is_active(self):
		# Without this the other tests would pass even with the old date: str | bool hint.
		self.assertTrue(frappe.flags.in_test)

	def test_accepts_date_object_as_the_weekly_action_script_passes(self):
		creation = now_datetime()
		self.assertEqual(get_approver(self.employee, date=getdate(creation)), self.manager)

	def test_accepts_datetime_object(self):
		self.assertEqual(get_approver(self.employee, date=now_datetime()), self.manager)

	def test_accepts_text_date_as_the_desk_sends(self):
		self.assertEqual(get_approver(self.employee, date=today()), self.manager)

	def test_accepts_no_date(self):
		self.assertEqual(get_approver(self.employee), self.manager)
		self.assertEqual(get_approver(self.employee, date=False), self.manager)
		self.assertEqual(get_approver(self.employee, date=None), self.manager)

	def test_keeps_skip_shift_supervisor_and_date_together(self):
		self.assertEqual(
			get_approver(self.employee, skip_shift_supervisor=True, date=datetime.date.today()),
			self.manager,
		)

	def test_get_approver_user_passes_a_date_object_through(self):
		self.assertEqual(get_approver_user(self.employee, date=getdate()), self.manager_user)

	def test_date_value_is_passed_on_unchanged(self):
		# The value must stay a date (not text or a bool) so the shift supervisor lookup still
		# filters Employee Schedule on the right day; text from the desk stays text.
		from frappe.utils.typing_validations import transform_parameter_types

		day = datetime.date(2026, 12, 24)
		_args, kwargs = transform_parameter_types(get_approver.__wrapped__, (self.employee,), {"date": day})
		self.assertIs(type(kwargs["date"]), datetime.date)
		self.assertEqual(kwargs["date"], day)

		_args, kwargs = transform_parameter_types(
			get_approver.__wrapped__, (self.employee,), {"date": "2026-12-24"}
		)
		self.assertEqual(kwargs["date"], "2026-12-24")

	def test_still_rejects_a_wrong_type(self):
		with self.assertRaises(FrappeTypeError):
			get_approver(self.employee, date=["2026-12-24"])
