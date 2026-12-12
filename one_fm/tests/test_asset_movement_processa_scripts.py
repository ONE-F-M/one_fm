# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Asset Issue Lifecycle - v1 process runs on Asset Movement.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one. The scripts are shared by every Asset Movement map.
"""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm import asset_custom
from one_fm.overrides.asset import AssetOverride


SCRIPTS = {
	"Asset Movement - Check Single Receiving Employee": """# A handover is routed to one incoming employee (the review task is assigned to one User),
# so two different To Employees in one movement send the process back to the creator.
to_employees = {row.to_employee for row in doc.assets if row.to_employee}
result["single_employee"] = len(to_employees) <= 1
if len(to_employees) > 1:
	result["message"] = "Multiple different receiving employees cannot be processed in a single transaction. Please create a separate Asset Movement entry for each receiving employee."
""",
	"Asset Movement - Set Handover Employee User": """# Stores the To Employee's User on the movement. The Review Asset Handover task is assigned to it.
to_employees = [row.to_employee for row in doc.assets if row.to_employee]
handover_user = None
if to_employees:
	handover_user = frappe.db.get_value("Employee", to_employees[0], "user_id")
doc.custom_handover_employee_user = handover_user
frappe.db.set_value("Asset Movement", doc.name, "custom_handover_employee_user", handover_user)
result["handover_user"] = handover_user
""",
	"Asset Movement - Validate Handover Action": """# Only the assigned incoming employee (or Administrator) may Receive or Reject the handover, and a
# rejection needs a Reason for Rejection. A movement with no handover user goes to the Stock Manager role.
doc.reload()
action = task_data.get("action")
handover_valid = True
message = ""
if action in ("Receive Asset", "Reject Asset"):
	if doc.custom_handover_employee_user and frappe.session.user not in (doc.custom_handover_employee_user, "Administrator"):
		handover_valid = False
		message = "Only the assigned incoming employee can receive or reject this asset handover."
	elif action == "Reject Asset" and not doc.custom_reason_for_rejection:
		handover_valid = False
		message = "Please select a Reason for Rejection before rejecting the asset handover."
result["handover_valid"] = handover_valid
result["message"] = message
""",
	"Asset Movement - Update Custodian on Transfer": """# Runs after Set Transferred (submit). Sets the asset's custodian and location to the receiver's.
for row in doc.assets:
	if row.to_employee:
		frappe.db.set_value("Asset", row.asset, "custodian", row.to_employee)
	if row.target_location:
		frappe.db.set_value("Asset", row.asset, "location", row.target_location)
""",
	"Asset Movement - Update Request for Material": """# Runs after Set Transferred (submit), and gives the units back when the movement is cancelled
# (docstatus 2 or task_data on_cancel). Issue adds to issued_quantity, Transfer to transferred_quantity.
if doc.rfm_reference:
	rfm_items = {row.name: row for row in frappe.get_doc("Request for Material", doc.rfm_reference).items}
	quantities = {}
	for row in doc.assets:
		if row.rfm_item_reference:
			quantities[row.rfm_item_reference] = quantities.get(row.rfm_item_reference, 0) + 1
	multiplier = -1 if (doc.docstatus == 2 or task_data.get("on_cancel")) else 1
	for rfm_item_name, qty in quantities.items():
		rfm_item = rfm_items.get(rfm_item_name)
		if rfm_item:
			issued = rfm_item.issued_quantity or 0
			transferred = rfm_item.transferred_quantity or 0
			if doc.purpose == "Issue":
				issued = issued + qty * multiplier
			elif doc.purpose == "Transfer":
				transferred = transferred + qty * multiplier
			frappe.db.set_value("Request for Material Item", rfm_item.name, {
				"issued_quantity": issued,
				"transferred_quantity": transferred,
				"custom_pending_quantity": rfm_item.qty - issued - transferred,
			})
""",
}

CHECK_SINGLE = "Asset Movement - Check Single Receiving Employee"
SET_HANDOVER_USER = "Asset Movement - Set Handover Employee User"
VALIDATE_HANDOVER = "Asset Movement - Validate Handover Action"
UPDATE_CUSTODIAN = "Asset Movement - Update Custodian on Transfer"
UPDATE_RFM = "Asset Movement - Update Request for Material"


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": "Asset Movement",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	exec(SCRIPTS[script_name], namespace)
	return result


def movement(**values):
	doc = frappe._dict(
		name="ASSET-MOV-TEST-1",
		purpose="Issue",
		docstatus=1,
		rfm_reference=None,
		custom_handover_employee_user=None,
		custom_reason_for_rejection=None,
		assets=[],
	)
	doc.reload = lambda: None
	doc.update(values)
	return doc


def row(**values):
	item = frappe._dict(asset="AST-1", to_employee=None, target_location=None, rfm_item_reference=None)
	item.update(values)
	return item


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestCheckSingleReceivingEmployee(FrappeTestCase):
	def test_two_to_employees_is_not_single(self):
		doc = movement(assets=[row(to_employee="EMP-1"), row(to_employee="EMP-2")])
		result = run(CHECK_SINGLE, doc)
		self.assertFalse(result["single_employee"])
		self.assertIn("Multiple different receiving employees", result["message"])

	def test_one_employee_on_two_rows_is_single(self):
		doc = movement(assets=[row(to_employee="EMP-1"), row(to_employee="EMP-1")])
		self.assertTrue(run(CHECK_SINGLE, doc)["single_employee"])

	def test_no_to_employee_is_single(self):
		doc = movement(assets=[row(), row()])
		self.assertTrue(run(CHECK_SINGLE, doc)["single_employee"])


class TestSetHandoverEmployeeUser(FrappeTestCase):
	def test_stores_the_to_employee_user(self):
		doc = movement(assets=[row(to_employee="EMP-1")])
		with patch("frappe.db.get_value", return_value="receiver@example.com") as get_value, \
				patch("frappe.db.set_value") as set_value:
			result = run(SET_HANDOVER_USER, doc)
		get_value.assert_called_once_with("Employee", "EMP-1", "user_id")
		set_value.assert_called_once_with(
			"Asset Movement", "ASSET-MOV-TEST-1", "custom_handover_employee_user", "receiver@example.com"
		)
		self.assertEqual(doc.custom_handover_employee_user, "receiver@example.com")
		self.assertEqual(result["handover_user"], "receiver@example.com")

	def test_no_to_employee_clears_the_user(self):
		doc = movement(assets=[row()], custom_handover_employee_user="old@example.com")
		with patch("frappe.db.set_value") as set_value:
			result = run(SET_HANDOVER_USER, doc)
		set_value.assert_called_once_with("Asset Movement", "ASSET-MOV-TEST-1", "custom_handover_employee_user", None)
		self.assertIsNone(doc.custom_handover_employee_user)
		self.assertIsNone(result["handover_user"])


class TestValidateHandoverAction(FrappeTestCase):
	def run_as(self, user, doc, action):
		with patch.object(frappe, "session", frappe._dict(user=user)):
			return run(VALIDATE_HANDOVER, doc, action=action)

	def test_another_user_cannot_receive_or_reject(self):
		doc = movement(custom_handover_employee_user="receiver@example.com", custom_reason_for_rejection="Wrong item")
		for action in ("Receive Asset", "Reject Asset"):
			result = self.run_as("other@example.com", doc, action)
			self.assertFalse(result["handover_valid"], action)
			self.assertIn("Only the assigned incoming employee", result["message"])

	def test_reject_with_no_reason_is_invalid(self):
		doc = movement(custom_handover_employee_user="receiver@example.com")
		result = self.run_as("receiver@example.com", doc, "Reject Asset")
		self.assertFalse(result["handover_valid"])
		self.assertIn("Reason for Rejection", result["message"])

	def test_receiver_can_receive_and_reject_with_a_reason(self):
		doc = movement(custom_handover_employee_user="receiver@example.com", custom_reason_for_rejection="Wrong item")
		self.assertTrue(self.run_as("receiver@example.com", doc, "Receive Asset")["handover_valid"])
		self.assertTrue(self.run_as("receiver@example.com", doc, "Reject Asset")["handover_valid"])

	def test_administrator_can_receive(self):
		doc = movement(custom_handover_employee_user="receiver@example.com")
		self.assertTrue(self.run_as("Administrator", doc, "Receive Asset")["handover_valid"])

	def test_no_handover_user_lets_the_stock_manager_receive(self):
		doc = movement()
		self.assertTrue(self.run_as("stock.manager@example.com", doc, "Receive Asset")["handover_valid"])


class TestUpdateCustodianOnTransfer(FrappeTestCase):
	def test_sets_custodian_and_location(self):
		doc = movement(assets=[
			row(asset="AST-1", to_employee="EMP-1", target_location="Store"),
			row(asset="AST-2", to_employee="EMP-1"),
			row(asset="AST-3", target_location="Yard"),
		])
		with patch("frappe.db.set_value") as set_value:
			run(UPDATE_CUSTODIAN, doc)
		self.assertEqual(
			[c.args for c in set_value.call_args_list],
			[
				("Asset", "AST-1", "custodian", "EMP-1"),
				("Asset", "AST-1", "location", "Store"),
				("Asset", "AST-2", "custodian", "EMP-1"),
				("Asset", "AST-3", "location", "Yard"),
			],
		)


class TestUpdateRequestForMaterial(FrappeTestCase):
	def rfm(self, **item_values):
		item = frappe._dict(
			name="RFM-ITEM-1", qty=5, issued_quantity=0, transferred_quantity=0, custom_pending_quantity=5
		)
		item.update(item_values)
		# A Document's items is an attribute; a _dict would return dict.items instead.
		return SimpleNamespace(items=[item])

	def run_script(self, doc, rfm, **task_data):
		with patch("frappe.get_doc", return_value=rfm) as get_doc, patch("frappe.db.set_value") as set_value:
			run(UPDATE_RFM, doc, **task_data)
		return get_doc, set_value

	def written(self, set_value):
		self.assertEqual(set_value.call_count, 1)
		args = set_value.call_args.args
		self.assertEqual(args[:2], ("Request for Material Item", "RFM-ITEM-1"))
		return args[2]

	def assets(self, count):
		return [row(asset=f"AST-{i}", rfm_item_reference="RFM-ITEM-1") for i in range(count)]

	def test_issue_adds_to_issued_quantity(self):
		doc = movement(purpose="Issue", rfm_reference="RFM-1", assets=self.assets(2))
		get_doc, set_value = self.run_script(doc, self.rfm())
		get_doc.assert_called_once_with("Request for Material", "RFM-1")
		self.assertEqual(
			self.written(set_value), {"issued_quantity": 2, "transferred_quantity": 0, "custom_pending_quantity": 3}
		)

	def test_transfer_adds_to_transferred_quantity(self):
		doc = movement(purpose="Transfer", rfm_reference="RFM-1", assets=self.assets(2))
		_, set_value = self.run_script(doc, self.rfm(issued_quantity=1))
		self.assertEqual(
			self.written(set_value), {"issued_quantity": 1, "transferred_quantity": 2, "custom_pending_quantity": 2}
		)

	def test_cancel_gives_the_units_back(self):
		doc = movement(purpose="Issue", rfm_reference="RFM-1", assets=self.assets(2), docstatus=2)
		_, set_value = self.run_script(doc, self.rfm(issued_quantity=3, custom_pending_quantity=2))
		self.assertEqual(
			self.written(set_value), {"issued_quantity": 1, "transferred_quantity": 0, "custom_pending_quantity": 4}
		)

	def test_on_cancel_task_data_gives_the_units_back(self):
		doc = movement(purpose="Transfer", rfm_reference="RFM-1", assets=self.assets(1))
		_, set_value = self.run_script(doc, self.rfm(transferred_quantity=1), on_cancel=True)
		self.assertEqual(
			self.written(set_value), {"issued_quantity": 0, "transferred_quantity": 0, "custom_pending_quantity": 5}
		)

	def test_no_rfm_reference_does_nothing(self):
		doc = movement(purpose="Issue", assets=self.assets(2))
		get_doc, set_value = self.run_script(doc, self.rfm())
		get_doc.assert_not_called()
		set_value.assert_not_called()

	def test_rows_without_an_rfm_item_are_skipped(self):
		doc = movement(purpose="Issue", rfm_reference="RFM-1", assets=[row(asset="AST-1")])
		_, set_value = self.run_script(doc, self.rfm())
		set_value.assert_not_called()


class TestAssetOverrideRunsAsTheEngine(FrappeTestCase):
	"""Processa refuses a native submit and cancel while an Asset Movement map is active.

	Asset submit natively inserts and submits a Receipt movement, so it runs under
	frappe.flags.bpmn_engine_action. A full submit and cancel of an Asset with a map active is
	checked on a local site, not here.
	"""

	def test_make_asset_movement_sets_the_flag_and_restores_it(self):
		seen = []
		frappe.flags.bpmn_engine_action = "before"
		try:
			with patch(
				"erpnext.assets.doctype.asset.asset.Asset.make_asset_movement",
				side_effect=lambda *a, **k: seen.append(frappe.flags.bpmn_engine_action),
				create=True,
			):
				AssetOverride.__new__(AssetOverride).make_asset_movement()
			self.assertEqual(seen, [True])
			self.assertEqual(frappe.flags.bpmn_engine_action, "before")
		finally:
			frappe.flags.bpmn_engine_action = None

	def test_make_asset_movement_restores_the_flag_when_it_fails(self):
		frappe.flags.bpmn_engine_action = None
		with patch(
			"erpnext.assets.doctype.asset.asset.Asset.make_asset_movement", side_effect=ValueError, create=True
		):
			with self.assertRaises(ValueError):
				AssetOverride.__new__(AssetOverride).make_asset_movement()
		self.assertFalse(frappe.flags.bpmn_engine_action)

	def test_on_asset_submit_makes_cancels_and_deletes_under_the_flag(self):
		seen = {}
		frappe.flags.bpmn_engine_action = None

		def record(name):
			def inner(*args, **kwargs):
				seen[name] = frappe.flags.bpmn_engine_action
			return inner

		movement_doc = frappe._dict(cancel=record("cancel"))
		with patch.object(asset_custom, "make_asset_movement", side_effect=record("make")), \
				patch("frappe.db.get_value", return_value="ASSET-MOV-1"), \
				patch("frappe.get_doc", return_value=movement_doc), \
				patch("frappe.delete_doc", side_effect=record("delete")):
			asset_custom.on_asset_submit(frappe._dict(name="AST-1"))

		self.assertEqual(seen, {"make": True, "cancel": True, "delete": True})
		self.assertFalse(frappe.flags.bpmn_engine_action)

	def test_on_asset_submit_restores_the_flag_when_it_fails(self):
		frappe.flags.bpmn_engine_action = None
		with patch.object(asset_custom, "make_asset_movement", side_effect=ValueError), \
				patch("frappe.db.get_value", return_value="ASSET-MOV-1"):
			with self.assertRaises(ValueError):
				asset_custom.on_asset_submit(frappe._dict(name="AST-1"))
		self.assertFalse(frappe.flags.bpmn_engine_action)
