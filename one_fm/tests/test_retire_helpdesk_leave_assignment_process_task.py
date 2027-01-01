import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.create_enrollment_status_process_task import (
	execute as create_process_task,
)
from one_fm.patches.v15_0.retire_helpdesk_leave_assignment_process_task import execute

METHOD = "one_fm.one_fm.utils.leave_application.manage_helpdesk_leave_assignments"
OTHER_METHOD = "one_fm.utils.send_enrollment_status"
TASK = "Pending Face Recognition Enrollment"


class TestRetireHelpdeskLeaveAssignmentProcessTask(FrappeTestCase):
	def setUp(self):
		create_process_task()
		self.task = frappe.db.get_value("Process Task", {"task": TASK}, "name")
		frappe.db.set_value("Process Task", self.task, {"method": METHOD, "is_active": 1})
		if not frappe.db.exists("Scheduled Job Type", {"method": METHOD}):
			frappe.get_doc(
				{"doctype": "Scheduled Job Type", "method": METHOD, "frequency": "Cron", "cron_format": "0 8 * * *"}
			).insert()

	def test_patch_deactivates_the_task_and_deletes_the_job_type(self):
		self.assertTrue(frappe.db.exists("Scheduled Job Type", {"method": METHOD}))

		execute()

		self.assertEqual(frappe.db.get_value("Process Task", self.task, "is_active"), 0)
		self.assertFalse(frappe.db.exists("Scheduled Job Type", {"method": METHOD}))

	def test_second_run_changes_nothing(self):
		execute()
		modified = frappe.db.get_value("Process Task", self.task, "modified")

		execute()

		self.assertEqual(frappe.db.get_value("Process Task", self.task, "is_active"), 0)
		self.assertEqual(frappe.db.get_value("Process Task", self.task, "modified"), modified)
		self.assertFalse(frappe.db.exists("Scheduled Job Type", {"method": METHOD}))

	def test_other_process_tasks_stay_active(self):
		frappe.db.set_value("Process Task", self.task, "method", OTHER_METHOD)

		execute()

		self.assertEqual(frappe.db.get_value("Process Task", self.task, "is_active"), 1)
