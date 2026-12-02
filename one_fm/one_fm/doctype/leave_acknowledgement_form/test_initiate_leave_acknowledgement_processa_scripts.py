# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Script the Initiate Leave Acknowledgement timer process runs as a script task.

The script lives on the site and moves between sites with the process export, so its
body is mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.model.document import Document
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, now_datetime, nowdate

FORM = "Leave Acknowledgement Form"
CREATE = "Create Acknowledgement Form"

SCRIPTS = {
	CREATE: """# Daily at 02:00: one Leave Acknowledgement Form per employee whose unexpired carried-forward
# Annual Leave in the current allocation is at or above the HR Settings annual leave threshold
# (60 when it is not set). An employee who already has a pending form created this year is skipped.
# The Leave Acknowledgement Lifecycle map starts on each insert and sets the first state.
# The timer sweep stops after 5 minutes, so the map pass only queues this script on the long
# queue. The queued pass has in_background set and does the work.
if not task_data.get("in_background"):
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=3600,
		job_id="Create Acknowledgement Form",
		deduplicate=True,
		script_name="Create Acknowledgement Form",
	)
	result["queued"] = True
else:
	from frappe.query_builder.functions import Sum

	date = frappe.utils.getdate()
	threshold = frappe.db.get_single_value("HR Settings", "annual_leave_threshold") or 60

	# Pending forms are the only draft forms (Pending Confirmation and Pending HR are docstatus 0).
	excluded = frappe.get_all(
		"Leave Acknowledgement Form",
		filters={"docstatus": 0, "creation": [">=", f"{date.year}-01-01"]},
		pluck="employee",
	)

	Ledger = frappe.qb.DocType("Leave Ledger Entry")
	LeaveAllocation = frappe.qb.DocType("Leave Allocation")
	cf_leaves = Sum(Ledger.leaves)
	query = (
		frappe.qb.from_(Ledger)
		.inner_join(LeaveAllocation).on(Ledger.transaction_name == LeaveAllocation.name)
		.select(Ledger.employee, cf_leaves.as_("cf_leaves"))
		.where(
			(Ledger.from_date <= date)
			& (Ledger.docstatus == 1)
			& (Ledger.transaction_type == "Leave Allocation")
			& (Ledger.is_expired == 0)
			& (Ledger.is_lwp == 0)
			& (Ledger.is_carry_forward == 1)
			& (Ledger.to_date.between(LeaveAllocation.from_date, LeaveAllocation.to_date))
			& (LeaveAllocation.from_date <= date)
			& (LeaveAllocation.to_date >= date)
			& (Ledger.leave_type == "Annual Leave")
		)
	)
	if excluded:
		query = query.where(Ledger.employee.notin(list(set(excluded))))
	rows = query.groupby(Ledger.employee).having(cf_leaves >= threshold).run(as_dict=True)

	created = 0
	errors = 0
	for row in rows:
		try:
			frappe.get_doc({"doctype": "Leave Acknowledgement Form", "employee": row.employee}).insert()
			frappe.db.commit()
			created += 1
		except Exception:
			frappe.db.rollback()
			frappe.log_error(message=frappe.get_traceback(), title="Error creating Leave Acknowledgement Form")
			errors += 1

	result["forms_created"] = created
	result["errors"] = errors
""",
}


def run(script_name, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {"frappe": frappe, "doc": frappe._dict(), "task_data": task_data, "result": result}
	exec(SCRIPTS[script_name], namespace)
	return result


def add_carry_forward_leaves(employee, leaves):
	"""Write an Annual Leave allocation and its carry-forward ledger row straight to the tables."""
	from_date, to_date = add_days(nowdate(), -30), add_days(nowdate(), 300)
	allocation = frappe.get_doc(
		{
			"doctype": "Leave Allocation",
			"name": frappe.generate_hash(length=12),
			"employee": employee,
			"leave_type": "Annual Leave",
			"from_date": from_date,
			"to_date": to_date,
			"docstatus": 1,
		}
	)
	allocation.db_insert()
	frappe.get_doc(
		{
			"doctype": "Leave Ledger Entry",
			"name": frappe.generate_hash(length=12),
			"employee": employee,
			"leave_type": "Annual Leave",
			"transaction_type": "Leave Allocation",
			"transaction_name": allocation.name,
			"from_date": from_date,
			"to_date": to_date,
			"leaves": leaves,
			"docstatus": 1,
			"is_carry_forward": 1,
			"is_expired": 0,
			"is_lwp": 0,
		}
	).db_insert()


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestCreateAcknowledgementFormQueue(FrappeTestCase):
	def test_the_map_pass_only_queues_once_with_deduplicate(self):
		with patch("frappe.enqueue") as enqueue, patch.object(Document, "insert") as insert:
			out = run(CREATE)

		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.args[0], "one_fm.grd.processa.run_server_script_in_background")
		self.assertEqual(enqueue.call_args.kwargs["queue"], "long")
		self.assertTrue(enqueue.call_args.kwargs["deduplicate"])
		self.assertEqual(enqueue.call_args.kwargs["script_name"], CREATE)
		insert.assert_not_called()
		self.assertEqual(out, {"queued": True})


class TestCreateAcknowledgementFormBackground(FrappeTestCase):
	OVER = "LEAVE-ACK-PROBE-OVER"
	UNDER = "LEAVE-ACK-PROBE-UNDER"
	PENDING = "LEAVE-ACK-PROBE-PENDING"

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.set_single_value("HR Settings", "annual_leave_threshold", 60)
		add_carry_forward_leaves(self.OVER, 60)
		add_carry_forward_leaves(self.UNDER, 59)
		add_carry_forward_leaves(self.PENDING, 70)
		now = now_datetime()
		frappe.get_doc(
			{
				"doctype": FORM,
				"name": frappe.generate_hash(length=10),
				"employee": self.PENDING,
				"date": nowdate(),
				"docstatus": 0,
				"creation": now,
				"modified": now,
				"owner": "Administrator",
				"modified_by": "Administrator",
			}
		).db_insert()

	def tearDown(self):
		frappe.db.rollback()

	def _run(self, fail_for=None):
		created = []

		def insert(doc, *args, **kwargs):
			if doc.employee == fail_for:
				raise frappe.ValidationError("probe")
			created.append(doc.employee)

		with (
			patch.object(Document, "insert", autospec=True, side_effect=insert),
			patch("frappe.db.commit"),
			patch("frappe.db.rollback"),
			patch("frappe.log_error") as log_error,
		):
			out = run(CREATE, in_background=True)
		return created, out, log_error

	def test_threshold_and_pending_form(self):
		created, out, _log_error = self._run()

		self.assertIn(self.OVER, created)
		self.assertNotIn(self.UNDER, created)
		self.assertNotIn(self.PENDING, created)
		self.assertEqual(out["forms_created"], len(created))

	def test_a_failing_insert_is_logged_and_the_rest_are_created(self):
		add_carry_forward_leaves("LEAVE-ACK-PROBE-FAILS", 80)

		created, out, log_error = self._run(fail_for="LEAVE-ACK-PROBE-FAILS")

		self.assertIn(self.OVER, created)
		self.assertNotIn("LEAVE-ACK-PROBE-FAILS", created)
		self.assertEqual(out["errors"], 1)
		self.assertEqual(log_error.call_count, 1)
