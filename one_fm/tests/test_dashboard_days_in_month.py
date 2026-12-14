from frappe.tests.utils import FrappeTestCase

from one_fm.api import dashboard_utils


class TestDashboardDaysInMonth(FrappeTestCase):
	def test_february_non_leap_year(self):
		self.assertEqual(dashboard_utils.days_in_month(2026, 2), 28)

	def test_february_leap_year(self):
		self.assertEqual(dashboard_utils.days_in_month(2028, 2), 29)

	def test_month_above_twelve_raises(self):
		with self.assertRaises(ValueError):
			dashboard_utils.days_in_month(2026, 13)
