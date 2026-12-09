import inspect
import os
from unittest.mock import patch

import frappe
from frappe.modules.patch_handler import get_patches_from_app
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.item import get_item_custom_fields
from one_fm.patches.v15_0.move_item_lifecycle_to_processa import execute
from one_fm.setup import workflow as workflow_setup
from one_fm.utils import validate_item

STATES = ("Draft", "Pending Approval", "Approved", "Rejected")
ITEM_STATES = (
	("TEST-ITEM-LC-APPROVED", "Approved", 0),
	("TEST-ITEM-LC-PENDING", "Pending Approval", 1),
	("TEST-ITEM-LC-DRAFT", "Draft", 1),
	("TEST-ITEM-LC-REJECTED", "Rejected", 1),
)
ITEM_NAMES = [row[0] for row in ITEM_STATES]
OTHER_DOCTYPE = "Note"
ACTION_MARKER = "TEST-ITEM-LC-ACTION"


class TestMoveItemLifecycleToProcessa(FrappeTestCase):
	def setUp(self):
		# Makes sure the Item workflow_state column exists before test rows are written.
		execute()
		self.addCleanup(self.cleanup)
		self.cleanup()

	def cleanup(self):
		frappe.delete_doc("Workflow", "Item", ignore_missing=True, ignore_permissions=True, force=True)
		frappe.db.delete("Item", {"name": ["in", ITEM_NAMES]})
		names = frappe.get_all(
			"Workflow Action", filters={"reference_name": ["like", f"{ACTION_MARKER}%"]}, pluck="name"
		)
		if names:
			frappe.db.delete("Workflow Action Permitted Role", {"parent": ["in", names]})
			frappe.db.delete("Workflow Action", {"name": ["in", names]})

	def create_item_workflow(self):
		for state in STATES:
			if not frappe.db.exists("Workflow State", state):
				frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": state}).insert(
					ignore_permissions=True
				)
		for action in ("Submit", "Approve"):
			if not frappe.db.exists("Workflow Action Master", action):
				frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert(
					ignore_permissions=True
				)
		frappe.get_doc(
			{
				"doctype": "Workflow",
				"workflow_name": "Item",
				"document_type": "Item",
				"is_active": 1,
				"workflow_state_field": "workflow_state",
				"states": [
					{"state": "Draft", "doc_status": "0", "allow_edit": "All"},
					{"state": "Pending Approval", "doc_status": "0", "allow_edit": "All"},
					{"state": "Approved", "doc_status": "0", "allow_edit": "All"},
				],
				"transitions": [
					{
						"state": "Draft",
						"action": "Submit",
						"next_state": "Pending Approval",
						"allowed": "All",
					},
					{
						"state": "Pending Approval",
						"action": "Approve",
						"next_state": "Approved",
						"allowed": "All",
					},
				],
			}
		).insert(ignore_permissions=True)

	def create_item_rows(self):
		for name, state, disabled in ITEM_STATES:
			item = frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": name,
					"item_name": name,
					"item_group": "All Item Groups",
					"stock_uom": "Nos",
					"workflow_state": state,
					"disabled": disabled,
				}
			)
			# A full Item insert needs many unrelated mandatory fields. Write the row directly.
			item.name = name
			item.set_user_and_timestamp()
			item.db_insert()

	def create_action(self, reference_doctype, suffix):
		action = frappe.get_doc(
			{
				"doctype": "Workflow Action",
				"reference_doctype": reference_doctype,
				"reference_name": f"{ACTION_MARKER}-{suffix}",
				"status": "Open",
				"workflow_state": "Pending Approval",
				"user": "Administrator",
				"permitted_roles": [{"role": "System Manager"}],
			}
		)
		action.insert(ignore_permissions=True, ignore_mandatory=True, ignore_links=True)
		return action.name

	def test_patch_removes_item_workflow_and_is_rerunnable(self):
		self.create_item_workflow()
		self.assertTrue(frappe.db.exists("Workflow", "Item"))

		execute()
		self.assertFalse(frappe.db.exists("Workflow", "Item"))

		execute()
		execute()
		self.assertFalse(frappe.db.exists("Workflow", "Item"))

	def test_patch_keeps_workflow_state_and_disabled_of_items(self):
		self.create_item_workflow()
		self.create_item_rows()

		execute()
		execute()

		for name, state, disabled in ITEM_STATES:
			values = frappe.db.get_value("Item", name, ["workflow_state", "disabled"], as_dict=True)
			self.assertEqual(values.workflow_state, state)
			self.assertEqual(int(values.disabled), disabled)

	def test_patch_ships_workflow_state_field(self):
		fields = get_item_custom_fields()["Item"]
		self.assertEqual(fields[0]["fieldname"], "workflow_state")
		self.assertEqual(fields[0]["fieldtype"], "Link")
		self.assertEqual(fields[0]["options"], "Workflow State")
		self.assertEqual(fields[0]["hidden"], 1)
		self.assertEqual(fields[0]["no_copy"], 1)

		self.assertFalse(frappe.db.exists("Workflow", "Item"))
		execute()
		self.assertTrue(frappe.get_meta("Item").has_field("workflow_state"))
		self.assertTrue(frappe.db.exists("Custom Field", "Item-workflow_state"))

	def test_patch_removes_item_workflow_actions_only(self):
		item_action = self.create_action("Item", "ITEM")
		other_action = self.create_action(OTHER_DOCTYPE, "OTHER")
		self.assertTrue(
			frappe.db.exists("Workflow Action Permitted Role", {"parent": item_action})
		)

		execute()

		self.assertFalse(frappe.db.exists("Workflow Action", item_action))
		self.assertFalse(frappe.db.exists("Workflow Action Permitted Role", {"parent": item_action}))
		self.assertEqual(frappe.db.count("Workflow Action", {"reference_doctype": "Item"}), 0)
		self.assertTrue(frappe.db.exists("Workflow Action", other_action))
		self.assertTrue(frappe.db.exists("Workflow Action Permitted Role", {"parent": other_action}))

	def test_saving_pending_approval_stock_item_sends_no_workflow_email(self):
		doc = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": "TEST-ITEM-LC-PENDING",
				"is_stock_item": 1,
				"workflow_state": "Pending Approval",
				"subitem_group": "Stationery",
			}
		)
		with patch("one_fm.utils.send_workflow_action_email") as send_email, patch(
			"one_fm.utils.get_users_with_role", return_value=["purchase.officer@example.com"]
		), patch("one_fm.utils.has_permission", return_value=True):
			validate_item(doc, "validate")

		send_email.assert_not_called()

	def test_validate_item_still_sets_fields_for_service_sub_group(self):
		doc = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": "TEST-ITEM-LC-SERVICE",
				"description": "Test service",
				"is_stock_item": 1,
				"subitem_group": "Service",
			}
		)
		validate_item(doc, "validate")

		self.assertEqual(doc.item_barcode, "TEST-ITEM-LC-SERVICE")
		self.assertEqual(doc.parent_item_group, "All Item Groups")
		self.assertEqual(doc.is_stock_item, 0)
		self.assertEqual(doc.description, "Test service")

	def test_validate_item_is_a_document_hook_only(self):
		self.assertNotIn(validate_item, frappe.whitelisted)

	def test_old_item_workflow_patch_is_gone(self):
		patches = [line.split()[0] for line in get_patches_from_app("one_fm")]
		self.assertNotIn("one_fm.patches.v15_0.update_item_workflow", patches)

	def test_workflow_setup_no_longer_names_item_json(self):
		source = inspect.getsource(workflow_setup)
		self.assertNotIn('"item.json"', source)
		self.assertIn('"rfp.json"', source)
		self.assertIn('"item_request_wf.json"', source)

	def test_item_workflow_file_is_no_longer_shipped(self):
		path = frappe.get_app_path("one_fm", "custom", "workflow", "item.json")
		self.assertFalse(os.path.exists(path))
