from frappe.tests.utils import FrappeTestCase

from one_fm.api import dashboard_utils


class TestDashboardMonthLabel(FrappeTestCase):
	def test_month_label_returns_month_and_year(self):
		self.assertEqual(dashboard_utils.month_label(2026, 3), "March 2026")

	def test_month_label_rejects_month_13(self):
		with self.assertRaises(ValueError):
			dashboard_utils.month_label(2026, 13)
