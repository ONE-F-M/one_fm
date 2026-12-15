# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the onboarding cancellation processes run as script tasks.

Onboard Employee Cancellation and Candidate Orientation Cancellation. The scripts live on the site and move with the process export, so their bodies are mirrored
here. test_site_scripts_match_this_file catches a site copy that has drifted from this one.
"""

import inspect
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

CANCELLATION = "processa.processa_engine.instances.cancellation"

SCRIPTS = {
	"Onboarding Cancellation - End Open Lifecycle": """# After Set Cancelled: ends the record's other open processes (its lifecycle map), so no task stays
# waiting on a cancelled record, and cancels their open ToDos. Cancellation maps are left alone.
# Safe to retry: a second run finds nothing open.
ended = []
for name in frappe.get_all(
	"BPMN Process Instance",
	filters={
		"context_doctype": doc.doctype,
		"context_docname": doc.name,
		"status": ["in", ["Queued", "Active", "Suspended"]],
		"process_model": ["not like", "%Cancellation%"],
	},
	pluck="name",
):
	for row in frappe.get_all("BPMN Active Task", filters={"parent": name, "status": "Waiting"}, pluck="name"):
		frappe.db.set_value("BPMN Active Task", row, "status", "Cancelled", update_modified=False)
	frappe.db.set_value("BPMN Process Instance", name, "status", "Cancelled")
	ended.append(name)

if ended:
	for todo in frappe.get_all(
		"ToDo", filters={"reference_type": doc.doctype, "reference_name": doc.name, "status": "Open"}, pluck="name"
	):
		frappe.db.set_value("ToDo", todo, "status", "Cancelled")
	frappe.db.set_value(doc.doctype, doc.name, "_assign", "[]", update_modified=False)

result["ended_instances"] = ended
""",
	"Candidate Orientation Cancellation - Request Onboarding Cancellation": """# After Set Cancelled: a cancelled orientation also cancels its onboarding (was CandidateOrientation.on_cancel ->
# update_onboarding_doc(cancel_oe=True)). The onboarding is cancelled through its own cancellation map, so its
# lifecycle is ended there. Skips an onboarding that is not submitted or already has a pending request.
# Safe to retry.
from processa.processa_engine.instances.cancellation import pending_cancellation, request_cancellation

oe = doc.onboard_employee
started = ""
if oe and frappe.db.get_value("Onboard Employee", oe, "docstatus") == 1 and not pending_cancellation("Onboard Employee", oe):
	started = request_cancellation("Onboard Employee", oe).get("instance", "")
result["onboarding_cancellation"] = started
""",
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	exec(SCRIPTS[script_name], {"frappe": frappe, "doc": doc, "task_data": task_data, "result": result, "bpmn_id": "test"})
	return result


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is not None:
				self.assertEqual(saved.strip(), body.strip(), name)


class TestEndOpenLifecycle(FrappeTestCase):
	doc = frappe._dict(doctype="Onboard Employee", name="HR-EMP-ONB-TEST")

	def end(self, instances):
		rows = {"BPMN Process Instance": instances, "BPMN Active Task": ["TASK-1"], "ToDo": ["TODO-1"]}
		with patch("frappe.get_all", side_effect=lambda doctype, **kw: rows[doctype]) as get_all, \
			patch("frappe.db.set_value") as set_value:
			result = run("Onboarding Cancellation - End Open Lifecycle", self.doc)
		return result, get_all, set_value

	def test_ends_the_lifecycle_and_its_tasks_and_todos(self):
		result, get_all, set_value = self.end(["BPMN-LIFE"])
		self.assertEqual(result["ended_instances"], ["BPMN-LIFE"])
		filters = get_all.call_args_list[0][1]["filters"]
		self.assertEqual(filters["process_model"], ["not like", "%Cancellation%"])
		written = [c[0][:3] for c in set_value.call_args_list]
		self.assertIn(("BPMN Active Task", "TASK-1", "status"), written)
		self.assertIn(("BPMN Process Instance", "BPMN-LIFE", "status"), written)
		self.assertIn(("ToDo", "TODO-1", "status"), written)
		self.assertIn(("Onboard Employee", "HR-EMP-ONB-TEST", "_assign"), written)

	def test_nothing_open_writes_nothing(self):
		result, _get_all, set_value = self.end([])
		self.assertEqual(result["ended_instances"], [])
		set_value.assert_not_called()


class TestRequestOnboardingCancellation(FrappeTestCase):
	"""A cancelled orientation asks for its onboarding's cancellation (was CandidateOrientation.on_cancel)."""

	def cascade(self, onboard_employee="HR-EMP-ONB-TEST", docstatus=1, pending=None):
		request = MagicMock(return_value={"instance": "BPMN-OE"})
		doc = frappe._dict(doctype="Candidate Orientation", name="CO-TEST", onboard_employee=onboard_employee)
		with patch(f"{CANCELLATION}.pending_cancellation", return_value=pending), \
			patch(f"{CANCELLATION}.request_cancellation", request), \
			patch("frappe.db.get_value", return_value=docstatus):
			result = run("Candidate Orientation Cancellation - Request Onboarding Cancellation", doc)
		return result, request

	def test_requests_the_onboarding_cancellation(self):
		result, request = self.cascade()
		request.assert_called_once_with("Onboard Employee", "HR-EMP-ONB-TEST")
		self.assertEqual(result["onboarding_cancellation"], "BPMN-OE")

	def test_skips_when_there_is_nothing_to_request(self):
		for kwargs in ({"onboard_employee": None}, {"docstatus": 0}, {"docstatus": 2}, {"pending": "BPMN-OLD"}):
			result, request = self.cascade(**kwargs)
			request.assert_not_called()
			self.assertEqual(result["onboarding_cancellation"], "", kwargs)


class TestCascadeLeftTheController(FrappeTestCase):
	def test_orientation_cancel_no_longer_cancels_the_onboarding(self):
		from one_fm.hiring.doctype.candidate_orientation import candidate_orientation

		doc = frappe._dict(workflow_state="Cancelled")
		with patch.object(candidate_orientation, "update_onboarding_doc") as update:
			candidate_orientation.CandidateOrientation.on_cancel(doc)
		update.assert_called_once_with(doc, True)

	def test_update_onboarding_doc_has_no_cancel_branch(self):
		from one_fm.hiring import utils

		self.assertNotIn("cancel_oe", inspect.signature(utils.update_onboarding_doc).parameters)
		onboarding = MagicMock()
		doc = frappe._dict(doctype="Candidate Orientation", name="CO-TEST", onboard_employee="HR-EMP-ONB-TEST",
			workflow_state="Cancelled", docstatus=2, progress=0)
		with patch("frappe.get_doc", return_value=onboarding):
			utils.update_onboarding_doc(doc, True)
		onboarding.save.assert_called_once()
		onboarding.cancel.assert_not_called()
