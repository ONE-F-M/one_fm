# Copyright (c) 2026, ONE FM and contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase


class TestPendingSuspensionCellDisplay(FrappeTestCase):
	"""
	WI-001694: the Pending Suspension colour/abbreviation on the Roster Matrix, and the
	guard that keeps the roster query working where the workflow is not installed.
	"""

	def setUp(self):
		self.roster_js = frappe.read_file(
			frappe.get_app_path("one_fm", "one_fm", "page", "roster", "roster.js")
		)
		self.roster_html = frappe.read_file(
			frappe.get_app_path("one_fm", "one_fm", "page", "roster", "roster.html")
		)

	def test_pending_suspension_has_its_own_colour_and_abbreviation(self):
		self.assertIn('"Pending Suspension": "pendingsuspensioncolor"', self.roster_js)
		self.assertIn('"Pending Suspension": "PS"', self.roster_js)

	def test_pending_suspension_colour_differs_from_suspended(self):
		# The two states must not be mistakable for one another on the matrix.
		self.assertIn(".pendingsuspensioncolor", self.roster_html)
		self.assertIn("#795548", self.roster_html)
		self.assertNotIn("pendingsuspensioncolor {\n\t\t\tbackground-color: #f55f02", self.roster_html)

	def test_legend_entry_sits_directly_under_on_the_job_training(self):
		# Explicitly requested placement.
		ojt = self.roster_html.index("On-the-job Training</div>")
		ps = self.roster_html.index("Pending Suspension (PS)</div>")
		self.assertLess(ojt, ps, "PS legend must come after On-the-job Training")

		between = self.roster_html[ojt:ps]
		self.assertEqual(
			between.count("cardtitlecolor"),
			1,
			"another legend entry was inserted between On-the-job Training and PS",
		)

	def test_cell_override_applies_after_the_existing_class_chain(self):
		# The override must not sit inside the availability/attendance if-chain, or it
		# would change how existing statuses are coloured.
		self.assertIn('if (workflow_state === "Pending Suspension") {', self.roster_js)
		self.assertIn('bgclass = classmap["Pending Suspension"];', self.roster_js)

	def test_abbreviation_is_prepended_not_replaced(self):
		# A day can also carry a post abbreviation or an OT record; that must survive.
		self.assertIn(
			'abbrv = `${abbr_map["Pending Suspension"]}<br>` + abbrv;', self.roster_js
		)


class TestRosterQueryWorkflowStateGuard(FrappeTestCase):
	def test_column_is_only_selected_when_it_exists(self):
		from unittest.mock import patch

		from one_fm.one_fm.page.roster.employee_map import get_workflow_state_select

		with patch("frappe.db.get_table_columns", return_value=["employee", "date"]):
			# Without the Custom Field, selecting the column would break the whole roster
			# with "Unknown column 'workflow_state'".
			self.assertEqual(get_workflow_state_select(), "NULL as workflow_state")

		with patch(
			"frappe.db.get_table_columns", return_value=["employee", "date", "workflow_state"]
		):
			self.assertEqual(get_workflow_state_select(), "es.workflow_state")

	def test_alias_is_always_present_so_the_client_can_rely_on_it(self):
		from unittest.mock import patch

		from one_fm.one_fm.page.roster.employee_map import get_workflow_state_select

		for columns in ([], ["workflow_state"]):
			with patch("frappe.db.get_table_columns", return_value=columns):
				self.assertIn("workflow_state", get_workflow_state_select())
