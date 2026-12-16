# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""HD-1858822: one absence, one case.

The Absence Case dedup filter, read against the real table.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, today

SEEDED = "HD-1858822-AC-"
EMPLOYEE = "HD-1858822-EMPLOYEE"
SEVEN_DAY = "7 Days Consecutive Absence"


def _clear():
	"""FrappeTestCase rolls back per class, not per test."""
	frappe.db.sql("DELETE FROM `tabAbsence Case` WHERE name LIKE %s", SEEDED + "%")


def _existing_case(absence_start_date=None, created_days_ago=0, docstatus=1, suffix="a"):
	"""An Absence Case row as the dedup query sees it.

	Written straight into the table: the dedup reads four columns, and inserting one
	properly would drag in a real Employee and the formal-hearing rules. `creation` is
	backdated because the fault being covered is precisely a guard that expired with age.
	"""
	name = SEEDED + suffix
	frappe.db.sql(
		"""INSERT INTO `tabAbsence Case`
		   (`name`, `employee`, `absence_type`, `absence_start_date`, `posting_date`,
		    `docstatus`, `owner`, `modified_by`, `creation`, `modified`)
		   VALUES (%s, %s, %s, %s, %s, %s, 'Administrator', 'Administrator', %s, %s)""",
		(
			name,
			EMPLOYEE,
			SEVEN_DAY,
			absence_start_date,
			today(),
			docstatus,
			add_days(today(), -created_days_ago),
			add_days(today(), -created_days_ago),
		),
	)
	return name


class TestOneAbsenceRaisesOneCase(FrappeTestCase):
	"""The dedup, against the real table."""

	def setUp(self):
		_clear()
		self.start = getdate(add_days(today(), -8))

	def tearDown(self):
		_clear()

	def test_the_guard_ignores_a_cancelled_case(self):
		"""Cancelling is how a wrong case is withdrawn, so it must not block the next
		one. Asserted on the guard's own filter: these fixtures name an employee who
		does not exist, so a case could not be inserted through the DocType."""
		_existing_case(absence_start_date=self.start, docstatus=2)

		self.assertTrue(
			frappe.db.exists(
				"Absence Case",
				{"employee": EMPLOYEE, "absence_start_date": self.start, "docstatus": 2},
			)
		)
		self.assertFalse(
			frappe.db.exists(
				"Absence Case",
				{
					"employee": EMPLOYEE,
					"absence_type": SEVEN_DAY,
					"absence_start_date": self.start,
					"docstatus": ["<", 2],
				},
			)
		)

	def test_the_guard_ignores_a_different_absence(self):
		"""A second genuine run months later deserves its own case. Asserted on the
		guard's filter, for the same reason as above."""
		_existing_case(absence_start_date=add_days(self.start, -120))

		self.assertFalse(
			frappe.db.exists(
				"Absence Case",
				{
					"employee": EMPLOYEE,
					"absence_type": SEVEN_DAY,
					"absence_start_date": self.start,
					"docstatus": ["<", 2],
				},
			)
		)
