import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.create_attendance_query_process_task import (
	execute as create_process_task,
)
from one_fm.patches.v15_0.remove_absence_case_detection_job import METHOD, execute


class TestRemoveAbsenceCaseDetectionJob(FrappeTestCase):
	def test_patch_removes_every_record_scheduling_the_job(self):
		create_process_task()
		if not frappe.db.exists("Scheduled Job Type", {"method": METHOD}):
			frappe.get_doc(
				{"doctype": "Scheduled Job Type", "method": METHOD, "frequency": "Cron", "cron_format": "30 5 * * *"}
			).insert()
		self.assertTrue(frappe.db.exists("Process Task", {"method": METHOD}))
		self.assertTrue(frappe.db.exists("Scheduled Job Type", {"method": METHOD}))
		self.assertTrue(frappe.db.exists("Method", METHOD))

		execute()

		self.assertFalse(frappe.db.exists("Scheduled Job Type", {"method": METHOD}))
		self.assertFalse(frappe.db.exists("Process Task", {"method": METHOD}))
		self.assertFalse(frappe.db.exists("Method", METHOD))

	def test_patch_runs_cleanly_when_nothing_is_left(self):
		execute()
		execute()

		self.assertFalse(frappe.db.exists("Process Task", {"method": METHOD}))
