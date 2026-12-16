from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate

from one_fm.api.v1.leave_application import new_leave_application
from one_fm.overrides.leave_application import LeaveApplicationOverride
from one_fm.tests.utils import create_test_leave_allocation, get_test_leave_type


class TestLeaveProofDocumentMobile(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.leave_type = get_test_leave_type(
			leave_type_name="Test Proof Leave", is_proof_document_required=1, allow_negative=1
		)
		name = frappe.get_all(
			"Employee", filters={"status": "Active", "user_id": ["is", "set"]}, pluck="name", limit=1
		)[0]
		frappe.db.set_value("Employee", name, "is_in_kuwait", 1)
		self.employee = frappe.get_doc("Employee", name)
		create_test_leave_allocation(
			employee=self.employee,
			leave_type=self.leave_type,
			company=self.employee.company,
			from_date=add_days(nowdate(), -30),
			to_date=add_days(nowdate(), 60),
		)

	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")

	def test_proof_document_is_on_the_leave_when_it_is_first_saved(self):
		def save_again_on_insert(doc):
			# Stands in for the lifecycle process, which saves the leave right after insert.
			frappe.get_doc("Leave Application", doc.name).save(ignore_permissions=True)

		with (
			patch.object(LeaveApplicationOverride, "after_insert", save_again_on_insert),
			patch("one_fm.api.v1.leave_application.get_waiting_leave_task", return_value={"task_id": "t"}),
			patch("one_fm.api.v1.leave_application.complete_leave_task"),
			patch("frappe.db.commit"),
		):
			leave = new_leave_application(
				self.employee.name,
				add_days(nowdate(), 5),
				add_days(nowdate(), 5),
				self.leave_type.name,
				"Open",
				"test",
				"Administrator",
				None,
				{
					"attachment_name": "proof.png",
					"attachment_hashed_name": f"{frappe.utils.random_string(10)}.png",
					"attachment_file": b"proof",
				},
				resumption_date=add_days(nowdate(), 6),
			)

		self.assertEqual(len(leave["proof_documents"]), 1)
		file_url = leave["proof_documents"][0]["attachments"]
		self.assertEqual(
			frappe.db.get_value("File", {"file_url": file_url}, ["attached_to_doctype", "attached_to_name"]),
			("Leave Application", leave["name"]),
		)
