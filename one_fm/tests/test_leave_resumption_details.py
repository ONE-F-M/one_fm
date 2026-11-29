# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-001873: the Resumption Confirmation Details block.

The "who is HelpDesk reminded about" tests were removed in WI-004996: that selection now
lives in the Processa script task "Select Returning Shift Workers On Leave" (process
annual_leave_resumption_lifecycle_bec2b521), not in this app.
"""

import frappe
from frappe.tests.utils import FrappeTestCase

# The leave types the resumption block is shown for.
RESUMPTION_LEAVE_TYPES = ("Annual Leave", "Leave Without Pay")

# The order the BA site has, top to bottom.
RESUMPTION_FIELD_ORDER = (
	"resumption_confirmation_details",
	"custom_could_the_employee_be_reached",
	"custom_action",
	"custom_reason_employee_not_reached",
	"custom_will_the_employee_return",
	"outcome",
	"custom_does_the_employee_need_additional_time_to_resume",
	"return_ticket_submitted",
	"actual_return_date",
	"column_break_resumption_details",
	"attach_return_ticket",
)


class TestTheResumptionBlock(FrappeTestCase):
	"""Asserted through get_meta, which is what the form renders from - so a Customize
	Form override of any of these fails here too."""

	def setUp(self):
		self.meta = frappe.get_meta("Leave Application")

	def test_the_fields_are_in_the_order_the_ba_site_has(self):
		fieldnames = [f.fieldname for f in self.meta.fields]
		positions = [fieldnames.index(name) for name in RESUMPTION_FIELD_ORDER]

		self.assertEqual(positions, sorted(positions), msg=str(RESUMPTION_FIELD_ORDER))

	def test_the_additional_time_question_comes_before_the_return_date_it_governs(self):
		fieldnames = [f.fieldname for f in self.meta.fields]

		self.assertLess(
			fieldnames.index("custom_does_the_employee_need_additional_time_to_resume"),
			fieldnames.index("actual_return_date"),
		)

	def test_the_section_is_only_for_shift_working_employees(self):
		depends_on = self.meta.get_field("resumption_confirmation_details").depends_on

		self.assertIn("doc.custom_shift_working", depends_on)
		# And still only for an approved Annual Leave or Leave Without Pay.
		self.assertIn("doc.workflow_state=='Approved'", depends_on)
		for leave_type in RESUMPTION_LEAVE_TYPES:
			self.assertIn(leave_type, depends_on)

	def test_a_return_date_is_not_demanded_while_more_time_is_being_asked_for(self):
		mandatory = self.meta.get_field("actual_return_date").mandatory_depends_on

		self.assertIn("doc.custom_will_the_employee_return == 'Yes'", mandatory)
		self.assertIn(
			"doc.custom_does_the_employee_need_additional_time_to_resume != 'Yes'", mandatory
		)

	def test_the_condition_reads_as_python_and_as_javascript(self):
		"""depends_on runs in the browser; the same string is also evaluated server-side
		for a mandatory check, so it has to be valid in both."""
		mandatory = self.meta.get_field("actual_return_date").mandatory_depends_on
		expression = mandatory.replace("eval:", "").replace("&&", "and").replace("||", "or")

		doc = frappe._dict(
			custom_will_the_employee_return="Yes",
			custom_does_the_employee_need_additional_time_to_resume="Yes",
		)
		self.assertFalse(frappe.safe_eval(expression, None, {"doc": doc}))

		doc.custom_does_the_employee_need_additional_time_to_resume = "No"
		self.assertTrue(frappe.safe_eval(expression, None, {"doc": doc}))
