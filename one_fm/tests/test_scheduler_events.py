from frappe.tests.utils import FrappeTestCase

from one_fm import hooks

REMOVED_JOB = "one_fm.api.tasks.update_shift_type"
PM_SHIFT_JOB = "one_fm.api.tasks.assign_pm_shift"
PM_VALIDATION_JOB = "one_fm.api.tasks.validate_pm_shift_assignment"
AM_VALIDATION_JOB = "one_fm.api.tasks.validate_am_shift_assignment"
AM_SHIFT_JOB = "one_fm.api.tasks.assign_am_shift"
ATTENDANCE_PENALTY_JOB = "one_fm.api.tasks.issue_penalties"
OVERTIME_SHIFT_JOB = "one_fm.api.tasks.overtime_shift_assignment"
HOURLY_ATTENDANCE_MARKING_JOB = "one_fm.overrides.attendance.run_attendance_marking_hourly"
AUTO_GENERATE_CHECKIN_JOB = "one_fm.overrides.employee_checkin.auto_generate_checkin"
DAY_OFF_MARKING_JOB = "one_fm.overrides.attendance.mark_day_off_for_yesterday"
CHECKIN_REMINDER_JOB = "one_fm.api.tasks.run_checkin_reminder"
SHIFT_REQUEST_REMINDER_JOB = "one_fm.api.tasks.notify_approver_about_pending_shift_request"
MISSING_CHECKIN_JOB = "one_fm.one_fm.doctype.missing_checkin.missing_checkin.create_missing_checkin_record"
MISSING_SHIFT_ASSIGNMENT_JOB = "one_fm.api.tasks.validate_shift_assignment"
ACTIVE_EMPLOYEE_ATTENDANCE_JOB = "one_fm.overrides.attendance.schedule_mark_for_active_employees"
DAILY_ATTENDANCE_MARKING_JOB = "one_fm.overrides.attendance.mark_all_attendance"


def _methods(node):
	"""Yield every dotted method listed anywhere under a scheduler_events value."""
	if isinstance(node, dict):
		for value in node.values():
			yield from _methods(value)
	elif isinstance(node, (list, tuple)):
		for value in node:
			yield from _methods(value)
	else:
		yield node


class TestSchedulerEvents(FrappeTestCase):
	def test_shift_type_sync_job_is_not_scheduled(self):
		self.assertNotIn(REMOVED_JOB, list(_methods(hooks.scheduler_events)))

	def test_pm_shift_assignment_job_is_not_scheduled(self):
		self.assertNotIn(PM_SHIFT_JOB, list(_methods(hooks.scheduler_events)))

	def test_pm_shift_assignment_validation_job_is_not_scheduled(self):
		self.assertNotIn(PM_VALIDATION_JOB, list(_methods(hooks.scheduler_events)))

	def test_am_shift_assignment_validation_job_is_not_scheduled(self):
		self.assertNotIn(AM_VALIDATION_JOB, list(_methods(hooks.scheduler_events)))

	def test_am_shift_assignment_job_is_not_scheduled(self):
		self.assertNotIn(AM_SHIFT_JOB, list(_methods(hooks.scheduler_events)))

	def test_attendance_penalty_job_is_not_scheduled(self):
		self.assertNotIn(ATTENDANCE_PENALTY_JOB, list(_methods(hooks.scheduler_events)))

	def test_overtime_shift_assignment_job_is_not_scheduled(self):
		self.assertNotIn(OVERTIME_SHIFT_JOB, list(_methods(hooks.scheduler_events)))

	def test_hourly_attendance_marking_job_is_not_scheduled(self):
		self.assertNotIn(HOURLY_ATTENDANCE_MARKING_JOB, list(_methods(hooks.scheduler_events)))

	def test_auto_generate_checkin_job_is_not_scheduled(self):
		self.assertNotIn(AUTO_GENERATE_CHECKIN_JOB, list(_methods(hooks.scheduler_events)))

	def test_day_off_marking_job_is_not_scheduled(self):
		self.assertNotIn(DAY_OFF_MARKING_JOB, list(_methods(hooks.scheduler_events)))

	def test_checkin_reminder_job_is_not_scheduled(self):
		self.assertNotIn(CHECKIN_REMINDER_JOB, list(_methods(hooks.scheduler_events)))

	def test_shift_request_reminder_job_is_not_scheduled(self):
		self.assertNotIn(SHIFT_REQUEST_REMINDER_JOB, list(_methods(hooks.scheduler_events)))

	def test_missing_checkin_job_is_not_scheduled(self):
		self.assertNotIn(MISSING_CHECKIN_JOB, list(_methods(hooks.scheduler_events)))

	def test_missing_shift_assignment_job_is_not_scheduled(self):
		self.assertNotIn(MISSING_SHIFT_ASSIGNMENT_JOB, list(_methods(hooks.scheduler_events)))

	def test_active_employee_attendance_job_is_not_scheduled(self):
		self.assertNotIn(ACTIVE_EMPLOYEE_ATTENDANCE_JOB, list(_methods(hooks.scheduler_events)))

	def test_daily_attendance_marking_job_is_not_scheduled(self):
		self.assertNotIn(DAILY_ATTENDANCE_MARKING_JOB, list(_methods(hooks.scheduler_events)))

	def test_quarter_hour_cron_key_is_gone(self):
		self.assertNotIn("0/15 * * * *", hooks.scheduler_events["cron"])

	def test_google_sheet_export_stays_on_its_own_key(self):
		methods = list(_methods(hooks.scheduler_events["cron"]["*/15 * * * *"]))
		self.assertIn(
			"one_fm.one_fm.doctype.google_sheet_data_export.exporter.update_google_sheet_daily", methods
		)
