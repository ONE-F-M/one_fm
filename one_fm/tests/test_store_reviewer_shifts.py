import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, get_datetime, getdate, today

from one_fm.operations.store_reviewer import fill_store_reviewer_shifts


def _make_employee(status="Active"):
	# Inserts only the columns Shift Assignment reads, so no payroll setup is needed.
	name = f"TEST-REVIEWER-{frappe.generate_hash(length=6)}"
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
	).insert(
		name,
		now,
		now,
		"Administrator",
		"Administrator",
		0,
		"Store Reviewer",
		"Store",
		status,
		company,
	).run()
	return name


def _make_shift_type(start, end):
	name = f"Morning|{start}-{end}|3 hours"
	if frappe.db.exists("Shift Type", name):
		return name
	shift_type = frappe.get_doc(
		{
			"doctype": "Shift Type",
			"shift_type": "Morning",
			"start_time": start,
			"end_time": end,
			"duration": 3,
		}
	)
	shift_type.insert()
	return shift_type.name


def _set_slots(shift_types):
	settings = frappe.get_single("Operation Settings")
	settings.set("store_reviewer_shift_types", [{"shift_type": name} for name in shift_types])
	settings.save()


def _set_reviewer(employee, shift_types):
	frappe.db.set_value("Employee", employee, "is_store_reviewer", 1)
	_set_slots(shift_types)


def _assignments(employee):
	return frappe.get_all(
		"Shift Assignment",
		filters={"employee": employee, "start_date": today(), "docstatus": 1},
		fields=["shift_type", "start_datetime", "end_datetime"],
		order_by="start_datetime asc",
	)


class TestStoreReviewerShifts(FrappeTestCase):
	def setUp(self):
		self.morning = _make_shift_type("00:17:00", "03:17:00")
		self.late = _make_shift_type("21:17:00", "00:17:00")
		self.employee = _make_employee()

	def test_submits_one_assignment_per_reviewer_shift_type(self):
		_set_reviewer(self.employee, [self.morning, self.late])

		fill_store_reviewer_shifts()

		assignments = _assignments(self.employee)
		self.assertEqual([a.shift_type for a in assignments], [self.morning, self.late])
		self.assertEqual(get_datetime(assignments[1].end_datetime).date(), getdate(add_days(today(), 1)))

	def test_keeps_slot_shift_types_when_the_reviewer_has_an_operations_shift(self):
		operations_shift = self._an_operations_shift([self.morning, self.late])
		site = frappe.db.get_value("Operations Shift", operations_shift, "site")
		frappe.db.set_value("Employee", self.employee, "shift", operations_shift)
		_set_reviewer(self.employee, [self.morning, self.late])

		fill_store_reviewer_shifts()

		assignments = frappe.get_all(
			"Shift Assignment",
			filters={"employee": self.employee, "start_date": today(), "docstatus": 1},
			fields=["shift_type", "shift", "site"],
			order_by="start_datetime asc",
		)
		self.assertEqual([a.shift_type for a in assignments], [self.morning, self.late])
		for assignment in assignments:
			self.assertEqual(assignment.shift, operations_shift)
			self.assertEqual(assignment.site, site)

	def _an_operations_shift(self, excluded_shift_types):
		name = frappe.db.get_value(
			"Operations Shift",
			{"status": "Active", "shift_type": ["not in", excluded_shift_types], "site": ["is", "set"]},
			"name",
			order_by="creation asc",
		)
		if not name:
			raise frappe.DoesNotExistError("No active Operations Shift on this site to test against")
		return name

	def test_running_again_adds_nothing(self):
		_set_reviewer(self.employee, [self.morning, self.late])

		fill_store_reviewer_shifts()
		fill_store_reviewer_shifts()

		self.assertEqual(len(_assignments(self.employee)), 2)

	def test_fills_only_the_missing_shift(self):
		_set_reviewer(self.employee, [self.morning])
		fill_store_reviewer_shifts()
		_set_reviewer(self.employee, [self.morning, self.late])

		fill_store_reviewer_shifts()

		self.assertEqual([a.shift_type for a in _assignments(self.employee)], [self.morning, self.late])

	def test_does_nothing_without_a_reviewer(self):
		_set_slots([self.morning])

		fill_store_reviewer_shifts()

		self.assertEqual(_assignments(self.employee), [])

	def test_every_flagged_employee_gets_every_slot(self):
		second = _make_employee()
		_set_reviewer(self.employee, [self.morning, self.late])
		frappe.db.set_value("Employee", second, "is_store_reviewer", 1)

		fill_store_reviewer_shifts()

		for employee in (self.employee, second):
			self.assertEqual([a.shift_type for a in _assignments(employee)], [self.morning, self.late])

	def test_an_unflagged_employee_gets_nothing(self):
		flagged = _make_employee()
		_set_reviewer(flagged, [self.morning, self.late])

		fill_store_reviewer_shifts()

		self.assertEqual(len(_assignments(flagged)), 2)
		self.assertEqual(_assignments(self.employee), [])

	def test_a_flagged_employee_who_has_left_gets_nothing_and_the_job_does_not_fail(self):
		left = _make_employee(status="Left")
		_set_reviewer(left, [self.morning])

		fill_store_reviewer_shifts()

		self.assertEqual(_assignments(left), [])
