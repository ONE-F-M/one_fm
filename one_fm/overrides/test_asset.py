# Copyright (c) 2026, ONE FM and contributors
# For license information, please see license.txt

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from erpnext.assets.doctype.asset.asset import Asset

from one_fm.overrides.asset import RFM_FUNCTION, RFM_SCRIPT, AssetOverride

SITE_RULES = "one_fm.one_fm.processa_rules.site_rules"


def make_asset():
	asset = AssetOverride.__new__(AssetOverride)
	asset.name = "ASSET-TEST-0001"
	return asset


class TestAssetCancelMovementEntries(FrappeTestCase):
	def setUp(self):
		frappe.flags.bpmn_engine_action = None

	def tearDown(self):
		frappe.flags.bpmn_engine_action = None

	def test_rfm_rule_runs_for_each_movement_then_native_cancel_under_the_flag(self):
		calls = []
		rule = MagicMock(
			side_effect=lambda movement, on_cancel=False: calls.append(
				("rule", movement, on_cancel, frappe.flags.bpmn_engine_action)
			)
		)

		def native(asset):
			calls.append(("native", frappe.flags.bpmn_engine_action))

		with (
			patch(SITE_RULES, return_value={RFM_FUNCTION: rule}) as site_rules,
			patch.object(AssetOverride, "get_submitted_movements", return_value=["AM-1", "AM-2"]),
			patch("frappe.get_doc", side_effect=lambda doctype, name: f"{doctype}:{name}"),
			patch.object(Asset, "cancel_movement_entries", native),
		):
			make_asset().cancel_movement_entries()

		site_rules.assert_called_once_with(RFM_SCRIPT)
		self.assertEqual(
			calls,
			[
				("rule", "Asset Movement:AM-1", True, True),
				("rule", "Asset Movement:AM-2", True, True),
				("native", True),
			],
		)
		self.assertIsNone(frappe.flags.bpmn_engine_action)

	def test_flag_is_restored_when_the_cancel_fails(self):
		frappe.flags.bpmn_engine_action = "before"
		with (
			patch(SITE_RULES, return_value={RFM_FUNCTION: MagicMock()}),
			patch.object(AssetOverride, "get_submitted_movements", return_value=["AM-1"]),
			patch("frappe.get_doc"),
			patch.object(Asset, "cancel_movement_entries", MagicMock(side_effect=ValueError)),
		):
			with self.assertRaises(ValueError):
				make_asset().cancel_movement_entries()

		self.assertEqual(frappe.flags.bpmn_engine_action, "before")

	def test_missing_script_raises_and_nothing_is_cancelled(self):
		native = MagicMock()
		with (
			patch(SITE_RULES, return_value=None),
			patch.object(AssetOverride, "get_submitted_movements", return_value=["AM-1"]),
			patch.object(Asset, "cancel_movement_entries", native),
		):
			with self.assertRaises(frappe.ValidationError):
				make_asset().cancel_movement_entries()

		native.assert_not_called()

	def test_no_submitted_movement_needs_no_script(self):
		native = MagicMock()
		with (
			patch(SITE_RULES) as site_rules,
			patch.object(AssetOverride, "get_submitted_movements", return_value=[]),
			patch.object(Asset, "cancel_movement_entries", native),
		):
			make_asset().cancel_movement_entries()

		site_rules.assert_not_called()
		native.assert_not_called()

	def test_submitted_movements_are_unique_and_ordered(self):
		with patch("frappe.get_all", return_value=["AM-1", "AM-1", "AM-2"]) as get_all:
			names = make_asset().get_submitted_movements()

		self.assertEqual(names, ["AM-1", "AM-2"])
		self.assertEqual(get_all.call_args.kwargs["filters"], {"asset": "ASSET-TEST-0001", "docstatus": 1})
