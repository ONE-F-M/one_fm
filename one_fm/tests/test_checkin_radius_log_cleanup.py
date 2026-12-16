import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, now_datetime

from one_fm.operations.doctype.checkin_radius_log.checkin_radius_log import CheckinRadiusLog


def _make_log(modified_days_ago):
	doc = frappe.get_doc(dict(
		doctype="Checkin Radius Log",
		latitude=29.3759,
		longitude=47.9774,
		geofence_radius=100,
		employee_id="TEST-CRL-CLEANUP",
		user_within_geofence_radius=1,
	))
	doc.insert(ignore_permissions=True, ignore_mandatory=True, ignore_links=True)
	frappe.db.set_value(
		"Checkin Radius Log",
		doc.name,
		"modified",
		add_days(now_datetime(), -modified_days_ago),
		update_modified=False,
	)
	return doc.name


class TestCheckinRadiusLogCleanup(FrappeTestCase):
	def test_clear_old_logs_deletes_old_and_keeps_recent(self):
		old = _make_log(31)
		recent = _make_log(1)

		CheckinRadiusLog.clear_old_logs(days=30)

		self.assertFalse(frappe.db.exists("Checkin Radius Log", old))
		self.assertTrue(frappe.db.exists("Checkin Radius Log", recent))

	def test_checkin_radius_log_registered_for_log_clearing(self):
		hooks = frappe.get_hooks("default_log_clearing_doctypes")
		self.assertIn("Checkin Radius Log", hooks)
		days = hooks["Checkin Radius Log"]
		days = days if isinstance(days, (list, tuple)) else [days]
		self.assertIn(30, days)
