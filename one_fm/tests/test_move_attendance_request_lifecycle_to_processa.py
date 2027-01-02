import inspect

import frappe
from frappe.modules.patch_handler import get_patches_from_app
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.move_attendance_request_lifecycle_to_processa import CLIENT_SCRIPTS, execute
from one_fm.setup import assignment_rule as assignment_rule_setup
from one_fm.setup import workflow as workflow_setup

DOCTYPE = "Attendance Request"
RULE = "Attendance Request Approval"
PATCH_NAME = "one_fm.patches.v15_0.move_attendance_request_lifecycle_to_processa"


def put(doctype, name, **values):
	"""Store a row without the controller; the patch only reads and writes columns."""
	if frappe.db.exists(doctype, name):
		frappe.db.set_value(doctype, name, values)
	else:
		frappe.get_doc({"doctype": doctype, "name": name, **values}).db_insert()
	return name


class TestMoveAttendanceRequestLifecycleToProcessa(FrappeTestCase):
	def test_patch_retires_the_old_setup_only(self):
		put("Workflow", DOCTYPE, document_type=DOCTYPE, is_active=1)
		put("Assignment Rule", RULE, document_type=DOCTYPE, disabled=0)
		todo = put("ToDo", "TEST-AR-LC-1", reference_type=DOCTYPE, reference_name="AR-TEST-1", status="Open")
		other_todo = put("ToDo", "TEST-AR-LC-2", reference_type="Note", reference_name="N-1", status="Open")
		action = put("Workflow Action", "TEST-AR-LC-1", reference_doctype=DOCTYPE, status="Open")
		other_action = put("Workflow Action", "TEST-AR-LC-2", reference_doctype="Note", status="Open")
		for name in CLIENT_SCRIPTS:
			put("Client Script", name, dt=DOCTYPE)

		for _run in range(2):  # safe to run again
			execute()
			self.assertEqual(frappe.db.get_value("Workflow", DOCTYPE, "is_active"), 0)
			self.assertEqual(frappe.db.get_value("Assignment Rule", RULE, "disabled"), 1)
			self.assertEqual(frappe.db.get_value("ToDo", todo, "status"), "Closed")
			self.assertEqual(frappe.db.get_value("ToDo", other_todo, "status"), "Open")
			self.assertFalse(frappe.db.exists("Workflow Action", action))
			self.assertTrue(frappe.db.exists("Workflow Action", other_action))
			self.assertFalse(frappe.db.exists("Client Script", {"name": ["in", CLIENT_SCRIPTS]}))

	def test_patch_is_registered(self):
		self.assertIn(PATCH_NAME, [line.split()[0] for line in get_patches_from_app("one_fm")])

	def test_setup_does_not_create_them_again(self):
		self.assertNotIn('"attendance_request.json"', inspect.getsource(workflow_setup))
		self.assertNotIn('"attendance_request_approval.json"', inspect.getsource(assignment_rule_setup))
