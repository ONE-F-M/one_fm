# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Asset Movement processes run as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one. The Asset Movement scripts are shared by the Issue, Transfer,
Reassignment and Receipt lifecycle maps; Update Request for Material is also run by the
Asset Movement Cancellation map and by the Asset cancel override.
"""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm import asset_custom
from one_fm.overrides.asset import AssetOverride


SCRIPTS = {
	"Asset Movement - Check Single Receiving Employee": """# One handover goes to one incoming employee, because the receive task goes to one user.
# The gate never throws: it sets single_employee and the map loops back to the fill task.
receivers = {d.to_employee for d in doc.get("assets") or [] if d.to_employee}
result["single_employee"] = len(receivers) <= 1
if not result["single_employee"]:
	frappe.msgprint(
		_("Multiple different receiving employees cannot be processed in a single transaction. "
			"Please create a separate Asset Movement entry for each receiving employee."),
		title=_("Asset Movement Not Sent"),
		indicator="orange",
	)
""",
	"Asset Movement - Set Handover Employee User": """# The receive task goes to the user of the first To Employee (custom_handover_employee_user).
# With no To Employee, or one without a user, the task goes to this role instead.
FALLBACK_ROLE = "Stock Manager"

to_employees = [d.to_employee for d in doc.get("assets") or [] if d.to_employee]
user = frappe.db.get_value("Employee", to_employees[0], "user_id") if to_employees else None
frappe.db.set_value("Asset Movement", doc.name, "custom_handover_employee_user", user, update_modified=False)
result["assigned_role"] = "" if user else FALLBACK_ROLE
""",
	"Asset Movement - Validate Handover Action": """# Only the assigned incoming employee (or Administrator) may receive or reject the handover,
# and a Reason for Rejection is needed to reject. The gate never throws: it sets handover_valid
# and the map gives the review task back.
handover_user = frappe.db.get_value("Asset Movement", doc.name, "custom_handover_employee_user")
reason = frappe.db.get_value("Asset Movement", doc.name, "custom_reason_for_rejection")
errors = []
if handover_user and frappe.session.user not in (handover_user, "Administrator"):
	errors.append(_("Only the assigned incoming employee can receive or reject this asset handover."))
if task_data.get("action") == "Reject Asset" and not reason:
	errors.append(_("Please select a Reason for Rejection before rejecting the asset handover."))

result["handover_valid"] = not errors
if errors:
	frappe.msgprint("<br>".join(errors), title=_("Handover Not Accepted"), indicator="orange")
""",
	"Asset Movement - Update Custodian on Transfer": """# Set each asset's custodian and location from the receiving employee and target location. Safe to rerun.
updated = []
for d in doc.get("assets") or []:
	if d.to_employee:
		frappe.db.set_value("Asset", d.asset, "custodian", d.to_employee)
	if d.target_location:
		frappe.db.set_value("Asset", d.asset, "location", d.target_location)
	if d.to_employee or d.target_location:
		updated.append(d.asset)

result["updated_assets"] = updated
""",
	"Asset Movement - Update Request for Material": """# Issued (purpose Issue) or transferred (purpose Transfer) quantity on the linked Request for Material
# rows, one unit per asset row, and the pending quantity left. A cancelled movement gives the units back.
# All values are worked out before anything is written.


def update_request_for_material(movement, on_cancel=False):
	if not movement.get("rfm_reference"):
		return {}

	units = {}
	for d in movement.get("assets") or []:
		if d.get("rfm_item_reference"):
			units[d.rfm_item_reference] = units.get(d.rfm_item_reference, 0) + 1
	if not units:
		return {}

	sign = -1 if on_cancel else 1
	flt = frappe.utils.flt
	updates = {}
	for row in frappe.get_all(
		"Request for Material Item",
		filters={"parent": movement.rfm_reference, "name": ["in", list(units)]},
		fields=["name", "qty", "issued_quantity", "transferred_quantity"],
	):
		issued, transferred = flt(row.issued_quantity), flt(row.transferred_quantity)
		if movement.purpose == "Issue":
			issued += units[row.name] * sign
		elif movement.purpose == "Transfer":
			transferred += units[row.name] * sign
		updates[row.name] = {
			"issued_quantity": issued,
			"transferred_quantity": transferred,
			"custom_pending_quantity": flt(row.qty) - issued - transferred,
		}

	for name, values in updates.items():
		frappe.db.set_value("Request for Material Item", name, values)
	return updates


if bpmn_id:
	cancelled = frappe.db.get_value("Asset Movement", doc.name, "docstatus") == 2
	result["rfm_rows_updated"] = len(update_request_for_material(doc, on_cancel=cancelled))
""",
	"Asset Movement Cancellation - Assign Reviewer": """# The cancel review goes to this role; any holder can take it.
result["assigned_role"] = "Stock Manager"
""",
}

CHECK_SINGLE = "Asset Movement - Check Single Receiving Employee"
SET_HANDOVER_USER = "Asset Movement - Set Handover Employee User"
VALIDATE_HANDOVER = "Asset Movement - Validate Handover Action"
UPDATE_CUSTODIAN = "Asset Movement - Update Custodian on Transfer"
UPDATE_RFM = "Asset Movement - Update Request for Material"
ASSIGN_REVIEWER = "Asset Movement Cancellation - Assign Reviewer"


def run(script_name, doc, bpmn_id="test", **task_data):
	"""Run a script the way the Processa engine does and return its namespace."""
	namespace = {
		"frappe": frappe,
		"_": frappe._,
		"doc": doc,
		"task_data": task_data,
		"result": {},
		"context_doctype": "Asset Movement",
		"context_docname": doc.name,
		"bpmn_id": bpmn_id,
	}
	exec(SCRIPTS[script_name], namespace)
	return namespace


def movement(**values):
	doc = frappe._dict(name="ASSET-MOV-TEST-1", purpose="Issue", rfm_reference=None, assets=[])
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
	def check(self, doc):
		with patch("frappe.msgprint") as msgprint:
			result = run(CHECK_SINGLE, doc)["result"]
		return result, msgprint

	def test_two_to_employees_is_not_single(self):
		result, msgprint = self.check(movement(assets=[row(to_employee="EMP-1"), row(to_employee="EMP-2")]))
		self.assertFalse(result["single_employee"])
		msgprint.assert_called_once()

	def test_one_employee_on_two_rows_is_single(self):
		result, msgprint = self.check(movement(assets=[row(to_employee="EMP-1"), row(to_employee="EMP-1")]))
		self.assertTrue(result["single_employee"])
		msgprint.assert_not_called()

	def test_no_to_employee_is_single(self):
		result, _msgprint = self.check(movement(assets=[row(), row()]))
		self.assertTrue(result["single_employee"])


class TestSetHandoverEmployeeUser(FrappeTestCase):
	def test_stores_the_to_employee_user(self):
		doc = movement(assets=[row(to_employee="EMP-1"), row(to_employee="EMP-1")])
		with patch("frappe.db.get_value", return_value="receiver@example.com") as get_value, \
				patch("frappe.db.set_value") as set_value:
			result = run(SET_HANDOVER_USER, doc)["result"]
		get_value.assert_called_once_with("Employee", "EMP-1", "user_id")
		set_value.assert_called_once_with(
			"Asset Movement", "ASSET-MOV-TEST-1", "custom_handover_employee_user", "receiver@example.com",
			update_modified=False,
		)
		self.assertEqual(result["assigned_role"], "")

	def test_no_user_goes_to_the_stock_manager_role(self):
		with patch("frappe.db.set_value") as set_value:
			result = run(SET_HANDOVER_USER, movement(assets=[row()]))["result"]
		self.assertIsNone(set_value.call_args.args[3])
		self.assertEqual(result["assigned_role"], "Stock Manager")


class TestValidateHandoverAction(FrappeTestCase):
	def validate(self, user, action, handover_user="receiver@example.com", reason=None):
		stored = {"custom_handover_employee_user": handover_user, "custom_reason_for_rejection": reason}
		with patch("frappe.db.get_value", side_effect=lambda doctype, name, field: stored[field]), \
				patch.object(frappe, "session", frappe._dict(user=user)), \
				patch("frappe.msgprint") as msgprint:
			result = run(VALIDATE_HANDOVER, movement(), action=action)["result"]
		return result["handover_valid"], msgprint

	def test_another_user_cannot_receive_or_reject(self):
		for action in ("Receive Asset", "Reject Asset"):
			valid, msgprint = self.validate("other@example.com", action, reason="Wrong item")
			self.assertFalse(valid, action)
			msgprint.assert_called_once()

	def test_reject_with_no_reason_is_invalid(self):
		valid, _msgprint = self.validate("receiver@example.com", "Reject Asset")
		self.assertFalse(valid)

	def test_receiver_can_receive_and_reject_with_a_reason(self):
		self.assertTrue(self.validate("receiver@example.com", "Receive Asset")[0])
		self.assertTrue(self.validate("receiver@example.com", "Reject Asset", reason="Wrong item")[0])

	def test_administrator_can_receive(self):
		self.assertTrue(self.validate("Administrator", "Receive Asset")[0])

	def test_no_handover_user_lets_any_assignee_receive(self):
		self.assertTrue(self.validate("stock.manager@example.com", "Receive Asset", handover_user=None)[0])


class TestUpdateCustodianOnTransfer(FrappeTestCase):
	def test_sets_custodian_and_location(self):
		doc = movement(assets=[
			row(asset="AST-1", to_employee="EMP-1", target_location="Store"),
			row(asset="AST-2", to_employee="EMP-1"),
			row(asset="AST-3", target_location="Yard"),
			row(asset="AST-4"),
		])
		with patch("frappe.db.set_value") as set_value:
			result = run(UPDATE_CUSTODIAN, doc)["result"]
		self.assertEqual(
			[c.args for c in set_value.call_args_list],
			[
				("Asset", "AST-1", "custodian", "EMP-1"),
				("Asset", "AST-1", "location", "Store"),
				("Asset", "AST-2", "custodian", "EMP-1"),
				("Asset", "AST-3", "location", "Yard"),
			],
		)
		self.assertEqual(result["updated_assets"], ["AST-1", "AST-2", "AST-3"])


class TestUpdateRequestForMaterial(FrappeTestCase):
	def rfm_row(self, **values):
		item = frappe._dict(name="RFM-ITEM-1", qty=5, issued_quantity=0, transferred_quantity=0)
		item.update(values)
		return item

	def assets(self, count):
		return [row(asset=f"AST-{i}", rfm_item_reference="RFM-ITEM-1") for i in range(count)]

	def give(self, doc, rfm_row, on_cancel=False):
		"""Call the rule function the way the Asset cancel override does."""
		with patch("frappe.get_all", return_value=[rfm_row]) as get_all, \
				patch("frappe.db.set_value") as set_value:
			rules = run(UPDATE_RFM, frappe._dict(name=""), bpmn_id="")
			rules["update_request_for_material"](doc, on_cancel=on_cancel)
		return get_all, set_value

	def written(self, set_value):
		self.assertEqual(set_value.call_count, 1)
		args = set_value.call_args.args
		self.assertEqual(args[:2], ("Request for Material Item", "RFM-ITEM-1"))
		return args[2]

	def test_issue_adds_to_issued_quantity(self):
		doc = movement(purpose="Issue", rfm_reference="RFM-1", assets=self.assets(2))
		get_all, set_value = self.give(doc, self.rfm_row())
		self.assertEqual(get_all.call_args.kwargs["filters"], {"parent": "RFM-1", "name": ["in", ["RFM-ITEM-1"]]})
		self.assertEqual(
			self.written(set_value), {"issued_quantity": 2, "transferred_quantity": 0, "custom_pending_quantity": 3}
		)

	def test_transfer_adds_to_transferred_quantity(self):
		doc = movement(purpose="Transfer", rfm_reference="RFM-1", assets=self.assets(2))
		_get_all, set_value = self.give(doc, self.rfm_row(issued_quantity=1))
		self.assertEqual(
			self.written(set_value), {"issued_quantity": 1, "transferred_quantity": 2, "custom_pending_quantity": 2}
		)

	def test_cancel_gives_the_units_back(self):
		doc = movement(purpose="Issue", rfm_reference="RFM-1", assets=self.assets(2))
		_get_all, set_value = self.give(doc, self.rfm_row(issued_quantity=3), on_cancel=True)
		self.assertEqual(
			self.written(set_value), {"issued_quantity": 1, "transferred_quantity": 0, "custom_pending_quantity": 4}
		)

	def test_no_rfm_reference_does_nothing(self):
		get_all, set_value = self.give(movement(assets=self.assets(2)), self.rfm_row())
		get_all.assert_not_called()
		set_value.assert_not_called()

	def test_rows_without_an_rfm_item_are_skipped(self):
		get_all, set_value = self.give(movement(rfm_reference="RFM-1", assets=[row()]), self.rfm_row())
		get_all.assert_not_called()
		set_value.assert_not_called()

	def test_map_step_reads_docstatus_to_pick_the_direction(self):
		doc = movement(purpose="Issue", rfm_reference="RFM-1", assets=self.assets(1))
		for docstatus, issued in ((1, 2), (2, 0)):
			with patch("frappe.db.get_value", return_value=docstatus), \
					patch("frappe.get_all", return_value=[self.rfm_row(issued_quantity=1)]), \
					patch("frappe.db.set_value") as set_value:
				result = run(UPDATE_RFM, doc)["result"]
			self.assertEqual(result["rfm_rows_updated"], 1)
			self.assertEqual(set_value.call_args.args[2]["issued_quantity"], issued, docstatus)

	def test_rule_load_runs_no_map_step(self):
		with patch("frappe.db.get_value") as get_value:
			namespace = run(UPDATE_RFM, movement(), bpmn_id="")
		get_value.assert_not_called()
		self.assertEqual(namespace["result"], {})


class TestAssignReviewer(FrappeTestCase):
	def test_review_goes_to_stock_manager(self):
		self.assertEqual(run(ASSIGN_REVIEWER, movement())["result"]["assigned_role"], "Stock Manager")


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
			):
				AssetOverride.__new__(AssetOverride).make_asset_movement()
			self.assertEqual(seen, [True])
			self.assertEqual(frappe.flags.bpmn_engine_action, "before")
		finally:
			frappe.flags.bpmn_engine_action = None

	def test_make_asset_movement_restores_the_flag_when_it_fails(self):
		frappe.flags.bpmn_engine_action = None
		with patch("erpnext.assets.doctype.asset.asset.Asset.make_asset_movement", side_effect=ValueError):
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

	def test_movements_from_the_asset_carry_a_reference_that_keeps_them_out_of_the_maps(self):
		made = []

		def get_doc(values):
			made.append(values)
			return MagicMock()

		asset = frappe._dict(name="AST-1", asset_name="Chair", company="C", purchase_receipt=None, purchase_invoice="PINV-1",
			asset_transfer=[frappe._dict(purpose="Receipt", location="L1", employee=None, transfer_date="2026-12-01"),
				frappe._dict(purpose="Issue", location="L2", employee="EMP-1", transfer_date="2026-12-01")])
		with patch("frappe.get_doc", side_effect=get_doc):
			asset_custom.make_asset_movement(asset)

		self.assertEqual([(m["purpose"], m["reference_doctype"], m["reference_name"]) for m in made],
			[("Receipt", "Purchase Invoice", "PINV-1"), ("Issue", "Asset", "AST-1")])

	def test_on_asset_submit_restores_the_flag_when_it_fails(self):
		frappe.flags.bpmn_engine_action = None
		with patch.object(asset_custom, "make_asset_movement", side_effect=ValueError), \
				patch("frappe.db.get_value", return_value="ASSET-MOV-1"):
			with self.assertRaises(ValueError):
				asset_custom.on_asset_submit(frappe._dict(name="AST-1"))
		self.assertFalse(frappe.flags.bpmn_engine_action)
