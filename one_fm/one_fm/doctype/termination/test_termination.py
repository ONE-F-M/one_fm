# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt
"""The Termination DocType and the Server Scripts its process map runs.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

import json

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0 import create_termination_workflow_states
from one_fm.tests.utils import make_employee

SCRIPTS = {
	"Termination - Update Employee Record": """# After the HR Manager approves: copy the Relieving Date from the Termination to the Employee and set the
# Employee's Reason for Leaving to "Termination". The Submit path already checked the Relieving Date.
# Safe to retry: it writes the same values again.
employee = frappe.get_doc("Employee", doc.employee)
employee.relieving_date = doc.relieving_date
employee.reason_for_leaving = "Termination"
employee.save()

result["employee"] = employee.name
result["relieving_date"] = str(doc.relieving_date)
result["reason_for_leaving"] = employee.reason_for_leaving
""",
	"Termination - Relieving Date Mandatory": """frappe.msgprint(frappe._("Enter the Relieving Date before submitting the Termination to the HR Manager."))
""",
}


def run(name, doc):
	result = {}
	exec(SCRIPTS[name], {"frappe": frappe, "doc": doc, "result": result})  # noqa: S102
	return result


class TestTerminationDocType(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.reload_doc("one_fm", "doctype", "termination")
		cls.meta = frappe.get_meta("Termination")

	def test_it_is_submittable(self):
		self.assertEqual(self.meta.is_submittable, 1)

	def test_it_is_named_ter_month_year_number(self):
		self.assertEqual(self.meta.autoname, "TER-.MM.-.YYYY.-.#####")

	def test_it_has_a_workflow_state_field(self):
		field = self.meta.get_field("workflow_state")
		self.assertEqual(field.fieldtype, "Link")
		self.assertEqual(field.options, "Workflow State")

	def test_the_penalty_link_filter_names_a_field_on_its_target(self):
		field = self.meta.get_field("penalty")
		target = frappe.get_meta(field.options)
		allowed = {field.options} | {d.options for d in target.get_table_fields()}
		for doctype, fieldname, _op, _value in json.loads(field.link_filters):
			self.assertIn(doctype, allowed)
			self.assertTrue(frappe.get_meta(doctype).has_field(fieldname), f"{doctype}.{fieldname}")

	def test_the_legal_manager_can_write_to_decide_the_legal_task(self):
		# the Legal Manager Decision task needs write permission to complete
		perms = [p for p in frappe.get_meta("Termination").permissions if p.role == "Legal Manager"]
		self.assertTrue(perms and perms[0].read and perms[0].write and not perms[0].submit)


class TestTerminationWorkflowStates(FrappeTestCase):
	def test_the_states_exist_after_the_patch_each_with_a_style(self):
		create_termination_workflow_states.execute()
		create_termination_workflow_states.execute()

		for state in create_termination_workflow_states.WORKFLOW_STATES:
			self.assertTrue(frappe.db.get_value("Workflow State", state, "style"), state)


class TestTerminationScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)

	def test_update_employee_record_sets_relieving_date_and_reason_and_is_safe_to_run_twice(self):
		user = "termination_test@example.com"
		employee = make_employee(user)
		employee_name = employee.name if employee else frappe.db.get_value("Employee", {"user_id": user})
		termination = frappe._dict(employee=employee_name, relieving_date=frappe.utils.add_days(frappe.utils.today(), 30))

		run("Termination - Update Employee Record", termination)
		run("Termination - Update Employee Record", termination)

		saved = frappe.db.get_value("Employee", employee_name, ["relieving_date", "reason_for_leaving"], as_dict=True)
		self.assertEqual(str(saved.relieving_date), str(termination.relieving_date))
		self.assertEqual(saved.reason_for_leaving, "Termination")
