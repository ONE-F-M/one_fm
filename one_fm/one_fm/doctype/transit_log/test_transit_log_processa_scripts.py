# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The four Server Scripts the Transit Log processes run, and the courier client and create functions around them.

The scripts are Transit Log - Fetch Reference Details, Transit Log - Check Tracking,
Transit Log - Ping Courier API and Transit Log - Update Received Qty.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here and run the way the Processa engine runs them.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.transit_log.transit_log_utils import (
	create_transit_log_from_po,
	create_transit_log_from_rfm,
)

UTILS = "one_fm.one_fm.doctype.transit_log.transit_log_utils."

SCRIPTS = {
	"Transit Log - Fetch Reference Details": """# Checks a Purchase Order or Request for Material can have a Transit Log and gives the values of the new log.
def new_log_values(source):
	if source.docstatus != 1:
		frappe.throw(frappe._("{0} {1} must be submitted before creating a Transit Log.").format(source.doctype, source.name))

	is_order = source.doctype == "Purchase Order"
	if not is_order and source.purpose != "Sample Stock Receipt":
		frappe.throw(frappe._("Transit Log can only be created for RFMs with purpose 'Sample Stock Receipt'."))

	existing = frappe.db.exists("Transit Log", {"reference_doctype": source.doctype, "reference_name": source.name})
	if existing:
		frappe.throw(frappe._("A Transit Log {0} already exists for {1} {2}.").format(existing, source.doctype, source.name))

	if is_order:
		rows = source.items
		items = [{"item_code": d.item_code, "item_name": d.item_name, "quantity": d.qty} for d in rows]
	else:
		rows = [d for d in source.items if d.item_code]
		if not rows:
			frappe.throw(frappe._("No items with Item Code found in this Request for Material."))
		items = [{"item_code": d.item_code, "item_name": d.item_name or d.requested_item_name, "quantity": d.qty} for d in rows]

	return {
		"reference_doctype": source.doctype,
		"reference_name": source.name,
		"purpose": (source.custom_purpose or "") if is_order else source.purpose,
		"courier": source.supplier if is_order else None,
		"items": items,
	}
""",
	"Transit Log - Update Received Qty": """# Completes the Pending Transit Logs of a document once every item is received, and runs that for all Pending logs in the map.
from frappe.utils import flt


def received_quantities(reference_doctype, reference_name):
	rows = []
	if reference_doctype == "Purchase Order":
		rows = frappe.get_all("Purchase Receipt Item", filters={"purchase_order": reference_name, "docstatus": 1}, fields=["item_code", "qty"])
	elif reference_doctype == "Request for Material":
		entries = frappe.get_all(
			"Stock Entry",
			filters={"one_fm_request_for_material": reference_name, "stock_entry_type": "Sample Stock Receipt", "docstatus": 1},
			pluck="name",
		)
		if entries:
			rows = frappe.get_all("Stock Entry Detail", filters={"parent": ["in", entries]}, fields=["item_code", "qty"])
	received = {}
	for row in rows:
		received[row.item_code] = received.get(row.item_code, 0) + flt(row.qty)
	return received


def complete_received_logs(reference_doctype, reference_name):
	logs = frappe.get_list(
		"Transit Log",
		filters={"reference_doctype": reference_doctype, "reference_name": reference_name, "status": "Pending"},
		pluck="name",
	)
	if not logs:
		return
	received = received_quantities(reference_doctype, reference_name)
	for name in logs:
		needed = {}
		for item in frappe.get_doc("Transit Log", name).transit_item_details:
			needed[item.item_code] = needed.get(item.item_code, 0) + flt(item.quantity)
		if needed and all(received.get(code, 0) >= qty for code, qty in needed.items()):
			frappe.db.set_value("Transit Log", name, {"status": "Completed", "transit_status": "Delivered"})


if bpmn_id == "task_update_received_qty":
	pending = frappe.get_list("Transit Log", filters={"status": "Pending"}, fields=["reference_doctype", "reference_name"])
	for reference in sorted({(d.reference_doctype, d.reference_name) for d in pending}):
		complete_received_logs(*reference)
""",
	"Transit Log - Check Tracking": """# Tells the map whether the Transit Log has a tracking number and whether its courier has an API to ask.
supplier = None
if doc.courier:
	supplier = frappe.db.get_value("Supplier", doc.courier, ["custom_is_courier", "custom_courier_api_provider"], as_dict=True)
result["tracking_given"] = bool(doc.tracking_number)
result["courier_api"] = bool(supplier and supplier.custom_is_courier and supplier.custom_courier_api_provider)
""",
	"Transit Log - Ping Courier API": """# Asks the courier API about each Pending Transit Log that has a tracking number and records the reply or Failed.
from frappe.utils import getdate, now_datetime
from one_fm.one_fm.doctype.transit_log.transit_log_utils import track_shipment

if bpmn_id == "task_ping_courier":
	filters = {"status": "Pending", "tracking_number": ["is", "set"], "courier": ["is", "set"]}
	if context_doctype == "Transit Log" and context_docname:
		filters["name"] = context_docname
	for log in frappe.get_list("Transit Log", filters=filters, fields=["name", "tracking_number", "courier"]):
		supplier = frappe.db.get_value("Supplier", log.courier, ["custom_is_courier", "custom_courier_api_provider"], as_dict=True)
		if not (supplier and supplier.custom_is_courier and supplier.custom_courier_api_provider):
			continue
		reply = {}
		try:
			reply = track_shipment(log.courier, log.tracking_number) or {}
		except Exception:
			frappe.log_error(title=frappe._("Transit Log API Sync Failed: {0}").format(log.name), message=frappe.get_traceback())
		values = {"api_sync_status": "Success" if reply else "Failed", "last_api_sync": now_datetime()}
		if reply.get("transit_status"):
			values["transit_status"] = reply["transit_status"]
		if reply.get("expected_delivery_date"):
			values["expected_delivery_date"] = getdate(reply["expected_delivery_date"])
		frappe.db.set_value("Transit Log", log.name, values)
""",
}


def run(script_name, bpmn_id="", **context):
	"""Run a script the way the Processa engine does and return its namespace."""
	namespace = {
		"frappe": frappe,
		"doc": frappe._dict(),
		"task_data": {},
		"result": {},
		"context_doctype": "",
		"context_docname": "",
		"bpmn_id": bpmn_id,
	}
	namespace.update(context)
	exec(SCRIPTS[script_name], namespace)
	return namespace


def order(**kw):
	fields = dict(
		doctype="Purchase Order", name="PO-1", docstatus=1, custom_purpose="Purchase", supplier="SUP-1",
		items=[frappe._dict(item_code="I1", item_name="Item 1", qty=5), frappe._dict(item_code="I2", item_name="Item 2", qty=2)],
	)
	fields.update(kw)
	return SimpleNamespace(**fields)


def request(**kw):
	fields = dict(
		doctype="Request for Material", name="RFM-1", docstatus=1, purpose="Sample Stock Receipt",
		items=[
			frappe._dict(item_code="I1", item_name="Item 1", qty=3),
			frappe._dict(item_code="", requested_item_name="Unlisted", qty=1),
			frappe._dict(item_code="I2", item_name="", requested_item_name="Requested 2", qty=4),
		],
	)
	fields.update(kw)
	return SimpleNamespace(**fields)


class TestNewLogValues(FrappeTestCase):
	def new_log_values(self, source, existing=None):
		rules = run("Transit Log - Fetch Reference Details")
		with patch("frappe.db.exists", return_value=existing):
			return rules["new_log_values"](source)

	def test_draft_source_is_refused(self):
		for source in (order(docstatus=0), request(docstatus=0)):
			with self.assertRaises(frappe.ValidationError):
				self.new_log_values(source)

	def test_second_log_is_refused(self):
		for source in (order(), request()):
			with self.assertRaises(frappe.ValidationError):
				self.new_log_values(source, existing="TL-1")

	def test_request_with_another_purpose_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.new_log_values(request(purpose="Purchase"))

	def test_request_without_item_codes_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.new_log_values(request(items=[frappe._dict(item_code="", requested_item_name="Unlisted", qty=1)]))

	def test_order_gives_its_purpose_courier_and_items(self):
		self.assertEqual(self.new_log_values(order()), {
			"reference_doctype": "Purchase Order",
			"reference_name": "PO-1",
			"purpose": "Purchase",
			"courier": "SUP-1",
			"items": [
				{"item_code": "I1", "item_name": "Item 1", "quantity": 5},
				{"item_code": "I2", "item_name": "Item 2", "quantity": 2},
			],
		})

	def test_request_gives_sample_purpose_no_courier_and_coded_items_only(self):
		self.assertEqual(self.new_log_values(request()), {
			"reference_doctype": "Request for Material",
			"reference_name": "RFM-1",
			"purpose": "Sample Stock Receipt",
			"courier": None,
			"items": [
				{"item_code": "I1", "item_name": "Item 1", "quantity": 3},
				{"item_code": "I2", "item_name": "Requested 2", "quantity": 4},
			],
		})


class TestCheckTracking(FrappeTestCase):
	def check(self, supplier, **fields):
		doc = frappe._dict(courier="DHL-CO", tracking_number="TRK-1")
		doc.update(fields)
		with patch("frappe.db.get_value", return_value=supplier) as get_value:
			result = run("Transit Log - Check Tracking", doc=doc)["result"]
		return result, get_value

	def test_tracking_number_and_courier_api_are_found(self):
		supplier = frappe._dict(custom_is_courier=1, custom_courier_api_provider="DHL")
		self.assertEqual(self.check(supplier)[0], {"tracking_given": True, "courier_api": True})

	def test_missing_tracking_number_is_reported(self):
		supplier = frappe._dict(custom_is_courier=1, custom_courier_api_provider="DHL")
		self.assertFalse(self.check(supplier, tracking_number="")[0]["tracking_given"])

	def test_supplier_without_an_api_is_reported(self):
		for supplier in (None, frappe._dict(custom_is_courier=0, custom_courier_api_provider="DHL"),
				frappe._dict(custom_is_courier=1, custom_courier_api_provider="")):
			self.assertFalse(self.check(supplier)[0]["courier_api"])

	def test_log_without_a_courier_reads_no_supplier(self):
		result, get_value = self.check(None, courier=None)
		self.assertFalse(result["courier_api"])
		get_value.assert_not_called()


class TestCompleteReceivedLogs(FrappeTestCase):
	def complete(self, log_items, received, reference_doctype="Purchase Order"):
		"""Run complete_received_logs for one Pending log and return the set_value mock."""
		def get_all(doctype, **kwargs):
			if doctype == "Stock Entry":
				return ["STE-1"]
			return [frappe._dict(item_code=code, qty=qty) for code, qty in received]

		log = SimpleNamespace(transit_item_details=[frappe._dict(item_code=c, quantity=q) for c, q in log_items])
		rules = run("Transit Log - Update Received Qty")
		with patch("frappe.get_list", return_value=["TL-1"]), patch("frappe.get_all", side_effect=get_all), \
			patch("frappe.get_doc", return_value=log), patch("frappe.db.set_value") as set_value:
			rules["complete_received_logs"](reference_doctype, "REF-1")
		return set_value

	def test_all_items_received_completes_the_log(self):
		set_value = self.complete([("I1", 5), ("I2", 2)], [("I1", 5), ("I2", 3)])
		set_value.assert_called_once_with("Transit Log", "TL-1", {"status": "Completed", "transit_status": "Delivered"})

	def test_sample_request_is_counted_from_stock_entries(self):
		set_value = self.complete([("I1", 5)], [("I1", 5)], reference_doctype="Request for Material")
		set_value.assert_called_once()

	def test_one_item_short_stays_pending(self):
		self.complete([("I1", 5), ("I2", 2)], [("I1", 5), ("I2", 1)]).assert_not_called()

	def test_part_received_stays_pending(self):
		self.complete([("I1", 5)], [("I1", 2)]).assert_not_called()

	def test_nothing_received_stays_pending(self):
		self.complete([("I1", 5)], []).assert_not_called()

	def test_log_without_items_stays_pending(self):
		self.complete([], [("I1", 5)]).assert_not_called()

	def test_item_on_two_lines_needs_the_total(self):
		self.complete([("I1", 5), ("I1", 5)], [("I1", 5)]).assert_not_called()
		self.complete([("I1", 5), ("I1", 5)], [("I1", 10)]).assert_called_once()

	def test_no_pending_log_reads_nothing_more(self):
		rules = run("Transit Log - Update Received Qty")
		with patch("frappe.get_list", return_value=[]), patch("frappe.get_all") as get_all:
			rules["complete_received_logs"]("Purchase Order", "PO-1")
		get_all.assert_not_called()

	def test_map_step_completes_each_pending_reference_once(self):
		pending = [
			frappe._dict(reference_doctype="Purchase Order", reference_name="PO-2"),
			frappe._dict(reference_doctype="Purchase Order", reference_name="PO-1"),
			frappe._dict(reference_doctype="Purchase Order", reference_name="PO-2"),
		]
		with patch("frappe.get_list", side_effect=[pending, [], []]) as get_list, patch("frappe.get_all") as get_all:
			run("Transit Log - Update Received Qty", bpmn_id="task_update_received_qty")
		self.assertEqual(get_list.call_count, 3)
		get_all.assert_not_called()


class TestPingCourierApi(FrappeTestCase):
	def ping(self, logs, suppliers, reply=None, error=None, **context):
		track = MagicMock(return_value=reply, side_effect=error)
		with patch("frappe.get_list", return_value=logs) as get_list, \
			patch("frappe.db.get_value", side_effect=lambda doctype, name, *a, **k: suppliers.get(name)), \
			patch(UTILS + "track_shipment", track), patch("frappe.db.set_value") as set_value, \
			patch("frappe.log_error") as log_error:
			run("Transit Log - Ping Courier API", bpmn_id="task_ping_courier", **context)
		return get_list, track, set_value, log_error

	def log(self, name="TL-1", courier="DHL-CO"):
		return frappe._dict(name=name, tracking_number="TRK-" + name, courier=courier)

	def test_only_pending_logs_with_a_number_and_courier_are_asked(self):
		get_list = self.ping([], {})[0]
		self.assertEqual(get_list.call_args.kwargs["filters"], {
			"status": "Pending", "tracking_number": ["is", "set"], "courier": ["is", "set"]})

	def test_only_the_open_log_is_asked_inside_the_lifecycle_map(self):
		get_list = self.ping([], {}, context_doctype="Transit Log", context_docname="TL-9")[0]
		self.assertEqual(get_list.call_args.kwargs["filters"]["name"], "TL-9")

	def test_courier_without_an_api_is_not_asked(self):
		suppliers = {
			"DHL-CO": frappe._dict(custom_is_courier=1, custom_courier_api_provider="DHL"),
			"NO-API": frappe._dict(custom_is_courier=1, custom_courier_api_provider=""),
			"NOT-COURIER": frappe._dict(custom_is_courier=0, custom_courier_api_provider="DHL"),
		}
		logs = [self.log("TL-1"), self.log("TL-2", "NO-API"), self.log("TL-3", "NOT-COURIER"), self.log("TL-4", "GONE")]
		_, track, set_value, _ = self.ping(logs, suppliers, reply={"transit_status": "transit"})
		track.assert_called_once_with("DHL-CO", "TRK-TL-1")
		self.assertEqual([c.args[1] for c in set_value.call_args_list], ["TL-1"])

	def test_reply_is_saved_as_success(self):
		suppliers = {"DHL-CO": frappe._dict(custom_is_courier=1, custom_courier_api_provider="DHL")}
		reply = {"transit_status": "transit", "expected_delivery_date": "2026-12-20"}
		set_value = self.ping([self.log()], suppliers, reply=reply)[2]
		values = set_value.call_args.args[2]
		self.assertEqual(values["api_sync_status"], "Success")
		self.assertEqual(values["transit_status"], "transit")
		self.assertEqual(str(values["expected_delivery_date"]), "2026-12-20")

	def test_empty_reply_gives_failed(self):
		suppliers = {"DHL-CO": frappe._dict(custom_is_courier=1, custom_courier_api_provider="DHL")}
		set_value = self.ping([self.log()], suppliers, reply={})[2]
		self.assertEqual(set_value.call_args.args[2]["api_sync_status"], "Failed")
		self.assertNotIn("transit_status", set_value.call_args.args[2])

	def test_error_gives_failed_and_is_logged(self):
		suppliers = {"DHL-CO": frappe._dict(custom_is_courier=1, custom_courier_api_provider="DHL")}
		_, _, set_value, log_error = self.ping([self.log()], suppliers, error=ValueError("boom"))
		self.assertEqual(set_value.call_args.args[2]["api_sync_status"], "Failed")
		log_error.assert_called_once()


class TestTrackShipment(FrappeTestCase):
	def supplier(self, provider):
		return SimpleNamespace(
			custom_courier_api_provider=provider,
			custom_api_key="key-field",
			custom_api_secret="secret-field",
			custom_api_account_number=" ACC-1 ",
			get_password=lambda field: f" test-{field} ",
		)

	def track(self, provider):
		from one_fm.one_fm.doctype.transit_log.transit_log_utils import track_shipment

		with patch("frappe.get_cached_doc", return_value=self.supplier(provider)):
			return track_shipment("COURIER-1", "TRK-1")

	def test_dhl_client_gets_the_stripped_key(self):
		with patch(UTILS + "_track_dhl", return_value={"transit_status": "DHL"}) as dhl, \
			patch(UTILS + "_track_fedex") as fedex, patch(UTILS + "_track_ups") as ups:
			self.assertEqual(self.track("DHL"), {"transit_status": "DHL"})
		dhl.assert_called_once_with("TRK-1", "test-custom_api_key")
		fedex.assert_not_called()
		ups.assert_not_called()

	def test_fedex_client_gets_key_secret_and_account(self):
		with patch(UTILS + "_track_dhl") as dhl, patch(UTILS + "_track_ups") as ups, \
			patch(UTILS + "_track_fedex", return_value={"transit_status": "FedEx"}) as fedex:
			self.assertEqual(self.track("FedEx"), {"transit_status": "FedEx"})
		fedex.assert_called_once_with("TRK-1", "test-custom_api_key", "test-custom_api_secret", "ACC-1")
		dhl.assert_not_called()
		ups.assert_not_called()

	def test_ups_client_gets_key_and_secret(self):
		with patch(UTILS + "_track_dhl") as dhl, patch(UTILS + "_track_fedex") as fedex, \
			patch(UTILS + "_track_ups", return_value={"transit_status": "UPS"}) as ups:
			self.assertEqual(self.track("UPS"), {"transit_status": "UPS"})
		ups.assert_called_once_with("TRK-1", "test-custom_api_key", "test-custom_api_secret")
		dhl.assert_not_called()
		fedex.assert_not_called()

	def test_unknown_provider_gives_an_empty_reply(self):
		with patch(UTILS + "_track_dhl") as dhl, patch(UTILS + "_track_fedex") as fedex, patch(UTILS + "_track_ups") as ups:
			self.assertEqual(self.track("Other"), {})
		for client in (dhl, fedex, ups):
			client.assert_not_called()

	def test_dhl_reaches_the_api_with_requests_patched(self):
		reply = MagicMock()
		reply.json.return_value = {"shipments": [{"status": {"statusCode": "transit"}, "estimatedTimeOfDelivery": "2026-12-20T10:00:00"}]}
		with patch("requests.get", return_value=reply) as get:
			result = self.track("DHL")
		self.assertEqual(result, {"transit_status": "transit", "expected_delivery_date": "2026-12-20"})
		self.assertEqual(get.call_args.kwargs["headers"], {"DHL-API-Key": "test-custom_api_key"})
		self.assertEqual(get.call_args.kwargs["params"], {"trackingNumber": "TRK-1"})


class TestCreateTransitLog(FrappeTestCase):
	def create(self, function, name, rules):
		log = MagicMock()
		log.name = "TL-1"
		source = MagicMock()
		with patch("frappe.has_permission") as has_permission, patch(UTILS + "site_rules", return_value=rules), \
			patch("frappe.get_doc", side_effect=[source, log]) as get_doc, patch("frappe.msgprint"):
			created = function(name)
		return created, source, log, get_doc, has_permission

	def rules(self):
		values = {"reference_doctype": "Purchase Order", "reference_name": "PO-1", "purpose": "Stock", "courier": "DHL", "items": [{"item_code": "I1"}]}
		return {"new_log_values": MagicMock(return_value=values)}

	def test_order_log_is_built_from_the_rule_values(self):
		rules = self.rules()
		created, source, log, get_doc, has_permission = self.create(create_transit_log_from_po, "PO-1", rules)
		self.assertEqual(created, "TL-1")
		has_permission.assert_called_once_with("Purchase Order", "read", throw=True)
		self.assertEqual(get_doc.call_args_list[0].args, ("Purchase Order", "PO-1"))
		source.check_permission.assert_called_once_with("read")
		rules["new_log_values"].assert_called_once_with(source)
		new_log = get_doc.call_args_list[1].args[0]
		self.assertEqual((new_log["doctype"], new_log["status"], new_log["courier"]), ("Transit Log", "Pending", "DHL"))
		self.assertEqual(new_log["transit_item_details"], [{"item_code": "I1"}])
		log.insert.assert_called_once_with(ignore_permissions=True)

	def test_request_log_reads_a_request_for_material(self):
		_, _, _, get_doc, has_permission = self.create(create_transit_log_from_rfm, "RFM-1", self.rules())
		has_permission.assert_called_once_with("Request for Material", "read", throw=True)
		self.assertEqual(get_doc.call_args_list[0].args, ("Request for Material", "RFM-1"))

	def test_missing_rules_are_refused(self):
		with patch("frappe.has_permission"), patch("frappe.get_doc") as get_doc, patch(UTILS + "site_rules", return_value=None):
			with self.assertRaises(frappe.ValidationError):
				create_transit_log_from_po("PO-1")
		self.assertEqual(get_doc.call_count, 1)
