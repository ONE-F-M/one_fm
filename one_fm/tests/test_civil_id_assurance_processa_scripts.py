import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm import utils
from one_fm.overrides import employee

JOB_PATH = "one_fm.utils.update_active_employees_assurance_level"


class TestCivilIdAssuranceLegacyJobRemoved(FrappeTestCase):
	def test_job_not_in_daily_scheduler_hooks(self):
		daily_jobs = frappe.get_hooks("scheduler_events").get("daily", [])
		self.assertNotIn(JOB_PATH, daily_jobs)

	def test_utils_functions_are_removed(self):
		for name in (
			"update_assurance_level_task",
			"call_to_get_assurance_level",
			"update_active_employees_assurance_level",
		):
			self.assertFalse(hasattr(utils, name), f"{name} still exists in one_fm.utils")

	def test_employee_override_functions_are_removed(self):
		for name in (
			"get_assurance_level_of_employee",
			"call_to_get_assurance_level",
			"update_active_employees_assurance_level",
		):
			self.assertFalse(hasattr(employee, name), f"{name} still exists in one_fm.overrides.employee")
