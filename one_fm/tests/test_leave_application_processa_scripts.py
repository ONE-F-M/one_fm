# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Leave Extension Lifecycle process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

import datetime
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase


SCRIPTS = {
	"Create Extension Leave Applications": """# Runs right after Set Approved (submit). Creates the paid and the unpaid Leave Application for the
# extra days. Each is inserted with status Approved; the Leave Application map's "From Leave
# Extension?" branch submits it and applies the approved-leave updates. Safe to rerun on Retry.
doc.reload()
# The paid/unpaid start and end dates are not stored fields: recompute them as validate does.
doc.calculate_leave_days()
reliever, reliever_name = frappe.db.get_value("Leave Application", doc.leave_application, ["custom_reliever_", "custom_reliever_name"])
paid_days = (doc.additional_leave_days or 0) - (doc.leave_without_pay or 0)
parts = []
if paid_days > 0:
	parts.append((doc.paid_leave_start_date, doc.paid_leave_end_date, True))
if (doc.leave_without_pay or 0) > 0:
	parts.append((doc.unpaid_leave_start_date, doc.unpaid_leave_end_date, False))

try:
	for from_date, to_date, is_paid in parts:
		if frappe.db.exists("Leave Application", {"custom_leave_extension_request": doc.name, "from_date": from_date, "docstatus": ["!=", 2]}):
			continue
		leave = frappe.new_doc("Leave Application")
		leave.employee = doc.employee
		leave.leave_type = doc.leave_type if is_paid else "Leave Without Pay"
		leave.custom_is_paid = is_paid
		leave.from_date = from_date
		leave.to_date = to_date
		leave.resumption_date = frappe.utils.add_to_date(to_date, days=1)
		leave.leave_approver = doc.approver
		leave.leave_approver_name = doc.approver_name
		leave.custom_reliever_ = reliever
		leave.custom_reliever_name = reliever_name
		leave.custom_leave_extension_request = doc.name
		leave.status = "Approved"
		leave.insert()
except Exception:
	frappe.log_error(message=frappe.get_traceback(), title="Error while creating leave application from leave extension request")
	raise
""",
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": "Leave Extension Request",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	exec(SCRIPTS[script_name], namespace)
	return result


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class FakeLeaveApplication:
	"""Stands in for a new Leave Application and records what the script does to it."""

	def __init__(self, store):
		self.store = store
		self.flags = frappe._dict()
		self.docstatus = 0

	def insert(self, *args, **kwargs):
		self.insert_args = (args, kwargs)
		self.store.append(self)
		return self

	def submit(self, *args, **kwargs):
		raise AssertionError("the script must only insert; the Leave Application map submits")


def d(day):
	return datetime.date(2026, 12, day)


def extension_request(paid=(d(1), d(2)), unpaid=(d(3), d(5))):
	"""A request whose stored dates are stale: only calculate_leave_days() sets the real ones."""
	doc = frappe._dict(
		name="LER-TEST-1",
		employee="HR-EMP-TEST-1",
		leave_type="Annual Leave",
		leave_application="HR-LAP-TEST-1",
		approver="approver@example.com",
		approver_name="Approver",
		additional_leave_days=0,
		leave_without_pay=0,
		paid_leave_start_date=None,
		paid_leave_end_date=None,
		unpaid_leave_start_date=None,
		unpaid_leave_end_date=None,
	)
	doc.calculations = 0
	doc.reload = lambda: None

	def calculate_leave_days():
		doc.calculations += 1
		paid_days = (paid[1] - paid[0]).days + 1 if paid else 0
		unpaid_days = (unpaid[1] - unpaid[0]).days + 1 if unpaid else 0
		doc.additional_leave_days = paid_days + unpaid_days
		doc.leave_without_pay = unpaid_days
		doc.paid_leave_start_date, doc.paid_leave_end_date = paid or (None, None)
		doc.unpaid_leave_start_date, doc.unpaid_leave_end_date = unpaid or (None, None)

	doc.calculate_leave_days = calculate_leave_days
	return doc


class TestCreateExtensionLeaveApplications(FrappeTestCase):
	def run_script(self, doc, store):
		def exists(doctype, filters=None, *args, **kwargs):
			return any(
				a.custom_leave_extension_request == filters["custom_leave_extension_request"]
				and a.from_date == filters["from_date"]
				for a in store
			)

		with patch("frappe.new_doc", side_effect=lambda dt: FakeLeaveApplication(store)) as new_doc, \
				patch("frappe.db.exists", side_effect=exists), \
				patch("frappe.db.get_value", return_value=("rel-1", "Reliever One")):
			run("Create Extension Leave Applications", doc)
		for call in new_doc.call_args_list:
			self.assertEqual(call.args, ("Leave Application",))

	def test_creates_one_paid_and_one_unpaid_application(self):
		store = []
		doc = extension_request()
		self.run_script(doc, store)

		self.assertEqual(len(store), 2)
		paid = next(a for a in store if a.custom_is_paid == 1)
		unpaid = next(a for a in store if a.custom_is_paid == 0)

		self.assertEqual((paid.leave_type, paid.from_date, paid.to_date, paid.resumption_date), ("Annual Leave", d(1), d(2), d(3)))
		self.assertEqual((unpaid.leave_type, unpaid.from_date, unpaid.to_date, unpaid.resumption_date), ("Leave Without Pay", d(3), d(5), d(6)))

		for application in store:
			self.assertEqual(application.status, "Approved")
			self.assertEqual(application.employee, "HR-EMP-TEST-1")
			self.assertEqual(application.leave_approver, "approver@example.com")
			self.assertEqual(application.leave_approver_name, "Approver")
			self.assertEqual(application.custom_reliever_, "rel-1")
			self.assertEqual(application.custom_reliever_name, "Reliever One")
			self.assertEqual(application.custom_leave_extension_request, "LER-TEST-1")

	def test_dates_come_from_calculate_leave_days(self):
		store = []
		doc = extension_request(paid=(d(10), d(11)), unpaid=(d(12), d(12)))
		self.run_script(doc, store)

		self.assertEqual(doc.calculations, 1)
		self.assertEqual(
			sorted((a.custom_is_paid, a.from_date, a.to_date) for a in store),
			[(0, d(12), d(12)), (1, d(10), d(11))],
		)

	def test_inserts_only_with_no_ignore_permissions_and_no_submit(self):
		store = []
		self.run_script(extension_request(), store)

		self.assertEqual(len(store), 2)
		for application in store:
			self.assertEqual(application.insert_args, ((), {}))
			self.assertNotIn("ignore_permissions", application.flags)
		# FakeLeaveApplication.submit raises, so reaching this line means nothing was submitted.
		body = SCRIPTS["Create Extension Leave Applications"]
		self.assertNotIn("ignore_permissions", body)
		self.assertNotIn(".submit(", body)

	def test_running_it_twice_creates_no_duplicate(self):
		store = []
		doc = extension_request()
		self.run_script(doc, store)
		self.run_script(doc, store)

		self.assertEqual(len(store), 2)
		self.assertEqual(sorted(a.custom_is_paid for a in store), [0, 1])

	def test_a_retry_only_fills_in_the_missing_application(self):
		store = []
		doc = extension_request()
		self.run_script(doc, store)
		store.remove(next(a for a in store if a.custom_is_paid == 0))

		self.run_script(doc, store)
		self.assertEqual(sorted(a.custom_is_paid for a in store), [0, 1])

	def test_only_paid_days_creates_only_a_paid_application(self):
		store = []
		self.run_script(extension_request(unpaid=None), store)
		self.assertEqual([(a.custom_is_paid, a.leave_type) for a in store], [(1, "Annual Leave")])

	def test_only_unpaid_days_creates_only_a_leave_without_pay_application(self):
		store = []
		self.run_script(extension_request(paid=None), store)
		self.assertEqual([(a.custom_is_paid, a.leave_type, a.from_date, a.to_date) for a in store], [(0, "Leave Without Pay", d(3), d(5))])
