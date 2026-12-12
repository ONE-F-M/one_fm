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
		frappe.flags.bpmn_engine_action = True

	def tearDown(self):
		frappe.flags.bpmn_engine_action = False

	def test_rfm_rule_runs_for_each_movement_before_native_cancel(self):
		calls = []
		rule = MagicMock(side_effect=lambda movement, on_cancel=False: calls.append(("rule", movement, on_cancel)))
		rules = {RFM_FUNCTION: rule}

		def native(asset):
			calls.append(("native",))

		with (
			patch(SITE_RULES, return_value=rules) as site_rules,
			patch.object(AssetOverride, "get_submitted_movements", return_value=["AM-1", "AM-2"]),
			patch("frappe.get_doc", side_effect=lambda doctype, name: f"{doctype}:{name}"),
			patch.object(Asset, "cancel_movement_entries", native),
		):
			make_asset().cancel_movement_entries()

		site_rules.assert_called_once_with(RFM_SCRIPT)
		self.assertEqual(
			calls,
			[
				("rule", "Asset Movement:AM-1", True),
				("rule", "Asset Movement:AM-2", True),
				("native",),
			],
		)

	def test_missing_script_raises_and_nothing_is_cancelled(self):
		native = MagicMock()
		with (
			patch(SITE_RULES, return_value=None),
			patch.object(Asset, "cancel_movement_entries", native),
		):
			with self.assertRaises(frappe.ValidationError):
				make_asset().cancel_movement_entries()

		native.assert_not_called()

	def test_without_engine_flag_only_the_native_cancel_runs(self):
		frappe.flags.bpmn_engine_action = False
		native = MagicMock()
		with (
			patch(SITE_RULES) as site_rules,
			patch.object(Asset, "cancel_movement_entries", native),
		):
			make_asset().cancel_movement_entries()

		site_rules.assert_not_called()
		native.assert_called_once()

	def test_submitted_movements_are_unique_and_ordered(self):
		with patch("frappe.get_all", return_value=["AM-1", "AM-1", "AM-2"]) as get_all:
			names = make_asset().get_submitted_movements()

		self.assertEqual(names, ["AM-1", "AM-2"])
		self.assertEqual(get_all.call_args.kwargs["filters"], {"asset": "ASSET-TEST-0001", "docstatus": 1})
