# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.utils import change_item_details

MODEL = "Item Amendment Lifecycle Model"
START_PROCESS = "processa.api.instances.start_process"


class TestItemAmendmentStartsProcessa(FrappeTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")

	def test_starts_the_process_with_the_given_values(self):
		result = {"instance": "INST-1", "status": "Running", "active_tasks": []}

		with patch("frappe.has_permission", return_value=True):
			with patch("frappe.db.get_value", return_value=MODEL) as get_value:
				with patch(START_PROCESS, return_value=result) as start_process:
					returned = change_item_details("ITEM-1", "New name", "New description")

		get_value.assert_called_once_with(
			"BPMN Process Model", {"process_name": "Item Amendment Lifecycle", "is_active": 1}
		)
		start_process.assert_called_once()
		model, doctype, docname, initial_data = start_process.call_args.args
		self.assertEqual((model, doctype, docname), (MODEL, "Item", "ITEM-1"))
		self.assertIsInstance(initial_data, str)
		self.assertEqual(
			json.loads(initial_data),
			{"new_item_name": "New name", "new_description": "New description"},
		)
		self.assertEqual(returned, result)

	def test_missing_name_and_description_are_sent_as_empty_strings(self):
		with patch("frappe.has_permission", return_value=True):
			with patch("frappe.db.get_value", return_value=MODEL):
				with patch(START_PROCESS, return_value={}) as start_process:
					change_item_details("ITEM-1")

		initial_data = start_process.call_args.args[3]
		self.assertEqual(json.loads(initial_data), {"new_item_name": "", "new_description": ""})

	def test_throws_when_the_process_is_not_active(self):
		with patch("frappe.has_permission", return_value=True):
			with patch("frappe.db.get_value", return_value=None):
				with patch(START_PROCESS) as start_process:
					with self.assertRaises(frappe.ValidationError) as ctx:
						change_item_details("ITEM-1", "New name", "New description")

		self.assertIn("The Item Amendment Lifecycle process is not active.", str(ctx.exception))
		start_process.assert_not_called()

	def test_user_without_read_permission_is_refused(self):
		with patch("frappe.has_permission", side_effect=frappe.PermissionError) as has_permission:
			with patch("frappe.db.get_value", return_value=MODEL):
				with patch(START_PROCESS) as start_process:
					with self.assertRaises(frappe.PermissionError):
						change_item_details("ITEM-1", "New name", "New description")

		has_permission.assert_called_once_with("Item", "read", doc="ITEM-1", throw=True)
		start_process.assert_not_called()

	def test_item_is_not_written(self):
		item = frappe.db.get_value("Item", {}, "name")
		if not item:
			self.skipTest("No Item exists on this site")

		fields = ["item_name", "description", "change_request"]
		before = frappe.db.get_value("Item", item, fields, as_dict=True)
		real_get_value = frappe.db.get_value

		def get_value(doctype, *args, **kwargs):
			if doctype == "BPMN Process Model":
				return MODEL
			return real_get_value(doctype, *args, **kwargs)

		with patch("frappe.db.get_value", side_effect=get_value):
			with patch(START_PROCESS, return_value={}):
				change_item_details(item, "Changed name", "Changed description")

		after = frappe.db.get_value("Item", item, fields, as_dict=True)
		self.assertEqual(before, after)

	def test_only_a_post_request_is_accepted(self):
		self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[change_item_details], ["POST"])
