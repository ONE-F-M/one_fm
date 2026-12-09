# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Roster Post Action Lifecycle process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase


SCRIPTS = {
	"Assign Roster Post Action": """# The task goes to the Site Supervisor User (task setting, as the old Assignment Rule did).
# A record with no Site Supervisor (about a third of them) goes to the Shift Supervisor's user instead;
# the engine uses this result only when the Site Supervisor User field is empty.
fallback = frappe.db.get_value("Employee", doc.supervisor, "user_id") if doc.supervisor else None
result["assigned_role"] = ""
result["assigned_user"] = doc.site_supervisor_user or fallback or ""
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
		"context_doctype": "Roster Post Actions",
		"context_docname": doc.name if doc else None,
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


class TestAssignRosterPostAction(FrappeTestCase):
	def doc(self, **values):
		base = {"doctype": "Roster Post Actions", "name": "test", "status": "Pending", "supervisor": "HR-EMP-1",
			"site_supervisor": "HR-EMP-2", "site_supervisor_user": "site@example.com"}
		return frappe._dict({**base, **values})

	def assign(self, doc, shift_supervisor_user):
		with patch("frappe.db.get_value", return_value=shift_supervisor_user) as get_value:
			result = run("Assign Roster Post Action", doc)
		return result, get_value

	def test_site_supervisor_user_gets_the_task(self):
		result, _ = self.assign(self.doc(), "shift@example.com")
		self.assertEqual(result["assigned_user"], "site@example.com")
		self.assertEqual(result["assigned_role"], "")

	def test_shift_supervisor_user_when_there_is_no_site_supervisor(self):
		result, get_value = self.assign(self.doc(site_supervisor=None, site_supervisor_user=None), "shift@example.com")
		self.assertEqual(result["assigned_user"], "shift@example.com")
		get_value.assert_called_once_with("Employee", "HR-EMP-1", "user_id")

	def test_shift_supervisor_without_a_user_leaves_the_task_unassigned(self):
		result, _ = self.assign(self.doc(site_supervisor=None, site_supervisor_user=None), None)
		self.assertEqual(result["assigned_user"], "")

	def test_no_shift_supervisor_skips_the_lookup(self):
		result, get_value = self.assign(self.doc(supervisor=None, site_supervisor=None, site_supervisor_user=None), "x")
		self.assertEqual(result["assigned_user"], "")
		get_value.assert_not_called()
