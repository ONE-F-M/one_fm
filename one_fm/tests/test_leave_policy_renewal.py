# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""The yearly Leave Policy Assignment renewal run."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, add_years, getdate, today

from one_fm.hiring.utils import create_leave_policy, get_expired_leave_policy_assignments


def _period_covering_today(effective_to):
	"""The period the chain reaches when every expired period after `effective_to` is passed."""
	effective_from = add_days(getdate(effective_to), 1)
	period_end = add_days(add_years(effective_from, 1), -1)
	while period_end < getdate(today()):
		effective_from = add_days(period_end, 1)
		period_end = add_days(add_years(effective_from, 1), -1)
	return effective_from, period_end


def _allocatable_leave_types(leave_policy):
	leave_types = frappe.get_all("Leave Policy Detail", filters={"parent": leave_policy},
		pluck="leave_type")
	return [d for d in leave_types if not frappe.db.get_value("Leave Type", d, "is_lwp")]


def _employee_due_for_renewal(unallocated_period=True):
	"""An employee whose newest submitted assignment has expired, so renewal is due.

	Read from the site rather than built here: the renewal only ever runs against employees
	that already carry a policy and a chain, and building that by hand would test the fixture
	rather than the job. With `unallocated_period` the period the chain reaches is free of
	allocations, which is the plain renewal; without it, the period is already covered.
	"""
	candidates = frappe.get_all("Leave Policy Assignment",
		filters={"docstatus": 1, "effective_to": ["<", getdate(today())]},
		fields=["name", "employee", "leave_policy", "effective_to", "carry_forward"],
		order_by="effective_to desc", limit_page_length=400)

	for assignment in candidates:
		if not assignment.leave_policy:
			continue
		if frappe.db.get_value("Employee", assignment.employee, "status") == "Left":
			continue
		if frappe.db.exists("Leave Policy Assignment", {"employee": assignment.employee,
			"docstatus": 1, "effective_to": [">", assignment.effective_to]}):
			continue

		leave_types = _allocatable_leave_types(assignment.leave_policy)
		if len(leave_types) < 2:
			continue

		effective_from, effective_to = _period_covering_today(assignment.effective_to)
		allocated = [d for d in leave_types if frappe.db.exists("Leave Allocation",
			{"employee": assignment.employee, "leave_type": d, "docstatus": 1,
			"from_date": ("<=", effective_to), "to_date": (">=", effective_from)})]

		if bool(allocated) != unallocated_period:
			return assignment, leave_types

	raise frappe.DoesNotExistError(
		"No employee on this site has an expired leave policy assignment to renew")


def _submitted_assignments(employee):
	return set(frappe.get_all("Leave Policy Assignment",
		filters={"employee": employee, "docstatus": 1}, pluck="name"))


class TestLeavePolicyRenewal(FrappeTestCase):
	def setUp(self):
		self.assignment, self.leave_types = _employee_due_for_renewal()
		self.employee = self.assignment.employee
		self.before = _submitted_assignments(self.employee)

	def _stop_the_chain_years_ago(self, years):
		"""Move the expiry of the newest assignment back, keeping the day it renews on."""
		expired_on = add_years(getdate(self.assignment.effective_to), -years)
		frappe.db.set_value("Leave Policy Assignment", self.assignment.name,
			"effective_to", expired_on, update_modified=False)
		self.assignment.effective_to = expired_on

	def _renew(self):
		create_leave_policy([frappe._dict(name=self.assignment.name)])
		created = _submitted_assignments(self.employee) - self.before
		return [frappe.get_doc("Leave Policy Assignment", d) for d in created]

	def test_renewal_creates_a_single_assignment_covering_today(self):
		"""A chain that stopped years ago is picked up again at the current period."""
		created = self._renew()

		self.assertEqual(len(created), 1)
		self.assertLessEqual(getdate(created[0].effective_from), getdate(today()))
		self.assertGreaterEqual(getdate(created[0].effective_to), getdate(today()))

	def test_a_chain_dead_for_years_is_resumed_at_the_current_period(self):
		"""Every period in between is passed over, not written, and not renewed into."""
		self._stop_the_chain_years_ago(3)

		created = self._renew()

		self.assertEqual(len(created), 1)
		self.assertLessEqual(getdate(created[0].effective_from), getdate(today()))
		self.assertGreaterEqual(getdate(created[0].effective_to), getdate(today()))

	def test_renewal_keeps_the_anniversary_of_the_chain(self):
		"""The periods are skipped whole, so the day the chain renews on does not drift."""
		self._stop_the_chain_years_ago(3)

		created = self._renew()
		anniversary = add_days(getdate(self.assignment.effective_to), 1)

		self.assertEqual(created[0].effective_from.month, anniversary.month)
		self.assertEqual(created[0].effective_from.day, anniversary.day)

	def test_renewal_never_creates_an_expired_assignment(self):
		"""An assignment that is over on the day it is written can never be renewed again."""
		self._stop_the_chain_years_ago(3)

		created = self._renew()

		self.assertTrue(created, "the renewal created nothing at all")
		for assignment in created:
			self.assertGreaterEqual(getdate(assignment.effective_to), getdate(today()))

	def test_assignment_expiring_today_is_renewed_from_tomorrow(self):
		"""The nightly renewal of a healthy chain is unchanged."""
		frappe.db.set_value("Leave Policy Assignment", self.assignment.name,
			"effective_to", getdate(today()), update_modified=False)
		self.assignment.effective_to = getdate(today())

		created = self._renew()

		self.assertEqual(len(created), 1)
		self.assertEqual(getdate(created[0].effective_from), add_days(getdate(today()), 1))

	def test_the_leaves_of_the_new_assignment_are_granted(self):
		created = self._renew()

		self.assertTrue(created[0].leaves_allocated)
		self.assertTrue(frappe.db.exists("Leave Allocation",
			{"leave_policy_assignment": created[0].name, "docstatus": 1}))

	def test_a_failed_grant_leaves_no_assignment_behind(self):
		"""The savepoint, without which an empty assignment blocks every later renewal."""
		target = "one_fm.overrides.leave_policy_assignment.LeavePolicyAssignmentOverride" \
			".grant_leave_alloc_for_employee"
		with patch(target, side_effect=frappe.ValidationError("grant failed")):
			self._renew()

		self.assertEqual(_submitted_assignments(self.employee), self.before)
		self.assertFalse(frappe.db.exists("Leave Policy Assignment",
			{"employee": self.employee, "docstatus": 1, "leaves_allocated": 0,
			"effective_to": (">=", getdate(today()))}))


class TestLeavePolicyRenewalOverExistingAllocation(FrappeTestCase):
	def setUp(self):
		self.assignment, self.leave_types = _employee_due_for_renewal(unallocated_period=False)
		self.employee = self.assignment.employee
		self.effective_from, self.effective_to = _period_covering_today(self.assignment.effective_to)
		self.allocated = [d for d in self.leave_types if frappe.db.exists("Leave Allocation",
			{"employee": self.employee, "leave_type": d, "docstatus": 1,
			"from_date": ("<=", self.effective_to), "to_date": (">=", self.effective_from)})]
		self.before = _submitted_assignments(self.employee)

	def test_the_rest_of_the_policy_is_still_allocated(self):
		"""One leave type held by hand must not cost the employee the other leave types."""
		create_leave_policy([frappe._dict(name=self.assignment.name)])
		created = _submitted_assignments(self.employee) - self.before

		self.assertEqual(len(created), 1)
		assignment = frappe.get_doc("Leave Policy Assignment", created.pop())
		granted = frappe.get_all("Leave Allocation",
			filters={"leave_policy_assignment": assignment.name, "docstatus": 1},
			pluck="leave_type")

		self.assertTrue(assignment.leaves_allocated)
		for leave_type in self.allocated:
			self.assertNotIn(leave_type, granted)
		self.assertEqual(sorted(granted), sorted(set(self.leave_types) - set(self.allocated)))

	def test_submitting_the_assignment_by_hand_still_raises(self):
		"""Only the scheduled renewal skips an allocated leave type, the desk is unchanged."""
		from hrms.hr.doctype.leave_allocation.leave_allocation import OverlapError

		assignment = frappe.new_doc("Leave Policy Assignment")
		assignment.employee = self.employee
		assignment.leave_policy = self.assignment.leave_policy
		assignment.effective_from = self.effective_from
		assignment.effective_to = self.effective_to
		assignment.carry_forward = self.assignment.carry_forward
		assignment.leaves_allocated = False
		assignment.insert(ignore_permissions=True)

		self.assertRaises(OverlapError, assignment.submit)


class TestExpiredLeavePolicyAssignmentSelection(FrappeTestCase):
	def setUp(self):
		self.assignment, _ = _employee_due_for_renewal()
		self.employee = self.assignment.employee

	def _selected_employees(self):
		return {d.employee for d in get_expired_leave_policy_assignments()}

	def test_an_expired_chain_is_selected(self):
		self.assertIn(self.employee, self._selected_employees())

	def test_an_employee_who_has_left_is_not_selected(self):
		frappe.db.set_value("Employee", self.employee, "status", "Left", update_modified=False)

		self.assertNotIn(self.employee, self._selected_employees())

	def test_an_assignment_that_has_not_expired_is_not_selected(self):
		frappe.db.set_value("Leave Policy Assignment", self.assignment.name,
			"effective_to", add_days(getdate(today()), 30), update_modified=False)

		self.assertNotIn(self.employee, self._selected_employees())

	def test_only_the_newest_assignment_of_an_employee_is_selected(self):
		selected = [d for d in get_expired_leave_policy_assignments() if d.employee == self.employee]

		self.assertEqual(len(selected), 1)
		self.assertEqual(selected[0].name, self.assignment.name)
