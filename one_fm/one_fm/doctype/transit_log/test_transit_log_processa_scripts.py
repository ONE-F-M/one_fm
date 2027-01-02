# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The four Server Scripts the Transit Log processes run, and the courier client and create functions around them.

The scripts are Transit Log - Fetch Reference Details, Transit Log - Check Tracking,
Transit Log - Ping Courier API and Transit Log - Update Received Qty.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.transit_log.transit_log import TransitLog
from one_fm.one_fm.doctype.transit_log.transit_log_utils import (
	create_transit_log_from_po,
	create_transit_log_from_rfm,
)

UTILS = "one_fm.one_fm.doctype.transit_log.transit_log_utils."

SCRIPTS = {
	"Transit Log - Check Tracking": """# Save Tracking needs both values. Without a tracking number the person chooses No Tracking.
if not doc.courier or not (doc.tracking_number or "").strip():
	frappe.throw(_("Enter the Courier and the Tracking Number, save, then click Save Tracking. Click No Tracking if the shipment has none."))
""",
	"Transit Log - Fetch Reference Details": """# The rules for a Transit Log made from a Purchase Order or a Request for Material.
# The Create Transit Log buttons and the Purchase Order map call new_log_values; the map step fills
# what a hand-made log left blank.
STOCK_PURPOSE = "Sample Stock Receipt"


def values_from(source):
	items = [d for d in source.get("items") if d.item_code]
	is_order = source.doctype == "Purchase Order"
	return {
		"reference_doctype": source.doctype,
		"reference_name": source.name,
		"purpose": (source.custom_purpose if is_order else source.purpose) or "",
		"courier": source.supplier if is_order else None,
		"status": "Pending",
		"api_sync_status": "Not Started",
		"transit_item_details": [
			{"item_code": d.item_code, "item_name": d.item_name or d.get("requested_item_name"), "quantity": d.qty} for d in items
		],
	}


def new_log_values(source):
	label = _(source.doctype)
	if source.docstatus != 1:
		frappe.throw(_("{0} {1} must be submitted before creating a Transit Log.").format(label, source.name))
	if source.doctype == "Request for Material" and source.purpose != STOCK_PURPOSE:
		frappe.throw(_("Transit Log can only be created for RFMs with purpose 'Sample Stock Receipt'."))
	existing = frappe.db.exists("Transit Log", {"reference_doctype": source.doctype, "reference_name": source.name})
	if existing:
		frappe.throw(_("A Transit Log {0} already exists for this {1}.").format(existing, label))
	values = values_from(source)
	if not values["transit_item_details"]:
		frappe.throw(_("No items with Item Code found in this {0}.").format(label))
	return values


if bpmn_id:
	blank = {"status": "Pending", "api_sync_status": "Not Started"}
	if doc.reference_doctype in ("Purchase Order", "Request for Material") and doc.reference_name:
		blank = values_from(frappe.get_doc(doc.reference_doctype, doc.reference_name))
	missing = {field: value for field, value in blank.items() if value and not doc.get(field)}
	if missing:
		doc.update(missing)
		doc.save()
	result["purpose"] = doc.purpose or ""
	result["filled_fields"] = sorted(missing)
""",
	"Transit Log - Ping Courier API": """# Asks the courier where the shipment is. In the lifecycle map: this log. In the 12-hour map: every
# Pending log with a courier and a tracking number.
from one_fm.one_fm.doctype.transit_log.transit_log_utils import track_shipment

filters = {"status": "Pending", "tracking_number": ["is", "set"], "courier": ["is", "set"]}
if context_docname:
	filters["name"] = context_docname

synced, failed = [], []
for log in frappe.get_all("Transit Log", filters=filters, fields=["name", "courier", "tracking_number"]):
	supplier = frappe.db.get_value("Supplier", log.courier, ["custom_is_courier", "custom_courier_api_provider"], as_dict=True)
	if not supplier or not supplier.custom_is_courier or not supplier.custom_courier_api_provider:
		continue
	values = {"api_sync_status": "Failed", "last_api_sync": frappe.utils.now_datetime()}
	try:
		reply = track_shipment(log.courier, log.tracking_number)
		if reply:
			values["api_sync_status"] = "Success"
			if reply.get("transit_status"):
				values["transit_status"] = reply["transit_status"]
			if reply.get("expected_delivery_date"):
				values["expected_delivery_date"] = frappe.utils.getdate(reply["expected_delivery_date"])
	except Exception:
		values = {"api_sync_status": "Failed", "last_api_sync": frappe.utils.now_datetime()}
		frappe.log_error(title="Courier status check failed", reference_doctype="Transit Log", reference_name=log.name)
	frappe.db.set_value("Transit Log", log.name, values)
	(synced if values["api_sync_status"] == "Success" else failed).append(log.name)

result["logs_synced"] = synced
result["logs_failed"] = failed
""",
	"Transit Log - Update Received Qty": """# Completes a Pending Transit Log once every item on it is received, and ends its waiting process.
# The Purchase Receipt and Stock Entry maps call complete_received_logs for their own order or request;
# the 12-hour map runs it for every Pending log.
from frappe.query_builder.functions import Sum

DONE_MESSAGE = "TransitLog_Completed_Action"


def received_quantities(reference_doctype, reference_name):
	if reference_doctype == "Purchase Order":
		Parent, Line = frappe.qb.DocType("Purchase Receipt"), frappe.qb.DocType("Purchase Receipt Item")
		condition = Line.purchase_order == reference_name
	elif reference_doctype == "Request for Material":
		Parent, Line = frappe.qb.DocType("Stock Entry"), frappe.qb.DocType("Stock Entry Detail")
		condition = (Parent.one_fm_request_for_material == reference_name) & (Parent.stock_entry_type == "Sample Stock Receipt")
	else:
		return {}
	return dict(
		(
			frappe.qb.from_(Line)
			.join(Parent)
			.on(Line.parent == Parent.name)
			.select(Line.item_code, Sum(Line.qty))
			.where(condition)
			.where(Parent.docstatus == 1)
			.groupby(Line.item_code)
		).run()
	)


def end_process(log_name):
	for instance in frappe.get_all(
		"BPMN Process Instance",
		filters={"context_doctype": "Transit Log", "context_docname": log_name, "status": "Active"},
		pluck="name",
	):
		try:
			frappe.get_doc("BPMN Process Instance", instance).receive_message(DONE_MESSAGE, {}, buffer=True)
		except Exception:
			frappe.log_error(title="Transit Log process not ended", reference_doctype="Transit Log", reference_name=log_name)


def complete_received_logs(reference_doctype=None, reference_name=None):
	filters = {"status": "Pending"}
	if reference_doctype:
		filters.update({"reference_doctype": reference_doctype, "reference_name": reference_name})
	completed = []
	for log in frappe.get_all("Transit Log", filters=filters, fields=["name", "reference_doctype", "reference_name"]):
		expected = {}
		for item in frappe.get_all(
			"Transit Item", filters={"parent": log.name, "parenttype": "Transit Log"}, fields=["item_code", "quantity"]
		):
			expected[item.item_code] = expected.get(item.item_code, 0) + frappe.utils.flt(item.quantity)
		received = received_quantities(log.reference_doctype, log.reference_name)
		if not expected or any(frappe.utils.flt(received.get(code)) < qty for code, qty in expected.items()):
			continue
		frappe.db.set_value("Transit Log", log.name, {"status": "Completed", "transit_status": "Delivered"})
		end_process(log.name)
		completed.append(log.name)
	return completed


if bpmn_id:
	result["transit_logs_completed"] = complete_received_logs()
	# A log completed by hand, or whose message did not arrive, ends here.
	open_logs = frappe.get_all("BPMN Process Instance", filters={"context_doctype": "Transit Log", "status": "Active"}, pluck="context_docname")
	for log_name in frappe.get_all("Transit Log", filters={"name": ["in", open_logs or [""]], "status": "Completed"}, pluck="name"):
		end_process(log_name)
""",
}


def run(script_name, bpmn_id="", **context):
	"""Run a script the way the Processa engine does and return its namespace."""
	namespace = {
		"frappe": frappe,
		"_": frappe._,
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
	return frappe._dict(fields, **kw)


def request(**kw):
	fields = dict(
		doctype="Request for Material", name="RFM-1", docstatus=1, purpose="Sample Stock Receipt",
		items=[
			frappe._dict(item_code="I1", item_name="Item 1", qty=3),
			frappe._dict(item_code="", requested_item_name="Unlisted", qty=1),
			frappe._dict(item_code="I2", item_name="", requested_item_name="Requested 2", qty=4),
		],
	)
	return frappe._dict(fields, **kw)


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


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
			"status": "Pending",
			"api_sync_status": "Not Started",
			"transit_item_details": [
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
			"status": "Pending",
			"api_sync_status": "Not Started",
			"transit_item_details": [
				{"item_code": "I1", "item_name": "Item 1", "quantity": 3},
				{"item_code": "I2", "item_name": "Requested 2", "quantity": 4},
			],
		})

	def test_map_step_fills_only_what_a_hand_made_log_left_blank(self):
		log = frappe._dict(reference_doctype="Purchase Order", reference_name="PO-1", courier="OTHER", status="Pending", save=MagicMock())
		with patch("frappe.get_doc", return_value=order()):
			result = run("Transit Log - Fetch Reference Details", bpmn_id="task_fetch", doc=log)["result"]
		self.assertEqual(result["filled_fields"], ["api_sync_status", "purpose", "transit_item_details"])
		self.assertEqual((log.courier, log.purpose, len(log.transit_item_details)), ("OTHER", "Purchase", 2))
		log.save.assert_called_once()


class TestCheckTracking(FrappeTestCase):
	def test_courier_and_number_are_both_needed(self):
		for fields in ({}, {"courier": "DHL-CO"}, {"tracking_number": "TRK-1"}, {"courier": "DHL-CO", "tracking_number": "  "}):
			with self.assertRaises(frappe.ValidationError, msg=fields):
				run("Transit Log - Check Tracking", doc=frappe._dict(fields))

	def test_courier_with_a_number_passes(self):
		run("Transit Log - Check Tracking", doc=frappe._dict(courier="DHL-CO", tracking_number="TRK-1"))


def insert_row(doctype, **fields):
	"""A bare row: only the fields the scripts read."""
	name = frappe.generate_hash(length=10)
	frappe.get_doc({"doctype": doctype, "name": name, **fields}).db_insert()
	return name


def make_log(items, reference_name, reference_doctype="Purchase Order"):
	log = insert_row("Transit Log", reference_doctype=reference_doctype, reference_name=reference_name, status="Pending")
	for code, quantity in items:
		insert_row("Transit Item", parent=log, parenttype="Transit Log", parentfield="transit_item_details", item_code=code, quantity=quantity)
	return log


class TestCompleteReceivedLogs(FrappeTestCase):
	def complete(self, log_items, received):
		"""Run the rule for one Pending log; True when it is Completed."""
		reference = frappe.generate_hash(length=10)
		log = make_log(log_items, reference)
		rules = run("Transit Log - Update Received Qty")
		rules["received_quantities"] = lambda *args: received
		completed = rules["complete_received_logs"]("Purchase Order", reference)
		done = completed == [log]
		self.assertEqual(
			frappe.db.get_value("Transit Log", log, ["status", "transit_status"]),
			("Completed", "Delivered") if done else ("Pending", None),
		)
		return done

	def test_all_items_received_completes_the_log(self):
		self.assertTrue(self.complete([("I1", 5), ("I2", 2)], {"I1": 5, "I2": 3}))

	def test_one_item_short_stays_pending(self):
		self.assertFalse(self.complete([("I1", 5), ("I2", 2)], {"I1": 5}))

	def test_part_received_stays_pending(self):
		self.assertFalse(self.complete([("I1", 5)], {"I1": 2}))

	def test_log_without_items_stays_pending(self):
		self.assertFalse(self.complete([], {"I1": 5}))

	def test_item_on_two_lines_needs_the_total(self):
		self.assertFalse(self.complete([("I1", 5), ("I1", 5)], {"I1": 5}))
		self.assertTrue(self.complete([("I1", 5), ("I1", 5)], {"I1": 10}))

	def test_order_counts_submitted_receipts_only(self):
		reference = frappe.generate_hash(length=10)
		for docstatus, qty in ((1, 2), (1, 3), (0, 50), (2, 50)):
			receipt = insert_row("Purchase Receipt", docstatus=docstatus)
			insert_row("Purchase Receipt Item", parent=receipt, parenttype="Purchase Receipt", parentfield="items", docstatus=docstatus,
				purchase_order=reference, item_code="I1", qty=qty)
		rules = run("Transit Log - Update Received Qty")
		self.assertEqual(rules["received_quantities"]("Purchase Order", reference), {"I1": 5})

	def test_request_counts_sample_receipts_only(self):
		reference = frappe.generate_hash(length=10)
		for entry_type, qty in (("Sample Stock Receipt", 4), ("Material Issue", 50)):
			entry = insert_row("Stock Entry", docstatus=1, stock_entry_type=entry_type, one_fm_request_for_material=reference)
			insert_row("Stock Entry Detail", parent=entry, parenttype="Stock Entry", parentfield="items", docstatus=1, item_code="I1", qty=qty)
		rules = run("Transit Log - Update Received Qty")
		self.assertEqual(rules["received_quantities"]("Request for Material", reference), {"I1": 4})


class TestPingCourierApi(FrappeTestCase):
	def ping(self, logs, suppliers, reply=None, error=None, **context):
		track = MagicMock(return_value=reply, side_effect=error)
		with patch("frappe.get_all", return_value=logs) as get_all, \
			patch("frappe.db.get_value", side_effect=lambda doctype, name, *a, **k: suppliers.get(name)), \
			patch(UTILS + "track_shipment", track), patch("frappe.db.set_value") as set_value, \
			patch("frappe.log_error") as log_error:
			run("Transit Log - Ping Courier API", bpmn_id="task_ping_courier", **context)
		return get_all, track, set_value, log_error

	def log(self, name="TL-1", courier="DHL-CO"):
		return frappe._dict(name=name, tracking_number="TRK-" + name, courier=courier)

	def test_only_pending_logs_with_a_number_and_courier_are_asked(self):
		get_all = self.ping([], {})[0]
		self.assertEqual(get_all.call_args.kwargs["filters"], {
			"status": "Pending", "tracking_number": ["is", "set"], "courier": ["is", "set"]})

	def test_only_the_open_log_is_asked_inside_the_lifecycle_map(self):
		get_all = self.ping([], {}, context_doctype="Transit Log", context_docname="TL-9")[0]
		self.assertEqual(get_all.call_args.kwargs["filters"]["name"], "TL-9")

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

	def test_unreadable_delivery_date_gives_failed(self):
		suppliers = {"DHL-CO": frappe._dict(custom_is_courier=1, custom_courier_api_provider="DHL")}
		reply = {"transit_status": "transit", "expected_delivery_date": "rubbish"}
		_, _, set_value, log_error = self.ping([self.log()], suppliers, reply=reply)
		values = set_value.call_args.args[2]
		self.assertEqual(values["api_sync_status"], "Failed")
		self.assertNotIn("transit_status", values)
		log_error.assert_called_once()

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
	def create(self, function, source):
		"""Create a log with the rules of the site script; the insert is recorded, not done."""
		source.check_permission = MagicMock()
		rules = run("Transit Log - Fetch Reference Details")
		real_get_doc, inserted = frappe.get_doc, []

		def insert(log, ignore_permissions=None):
			log.name = "TL-1"
			inserted.append(log)

		with patch("frappe.has_permission") as has_permission, patch(UTILS + "site_rules", return_value=rules), \
			patch("frappe.get_doc", side_effect=lambda *a: source if a == (source.doctype, source.name) else real_get_doc(*a)), \
			patch.object(TransitLog, "insert", insert), patch("frappe.db.exists", return_value=None), patch("frappe.msgprint"):
			created = function(source.name)
		self.assertEqual(created, "TL-1")
		has_permission.assert_called_once_with(source.doctype, "read", throw=True)
		source.check_permission.assert_called_once_with("read")
		return inserted[0]

	def test_order_log_has_the_rule_values(self):
		log = self.create(create_transit_log_from_po, order())
		self.assertEqual(
			(log.reference_doctype, log.reference_name, log.purpose, log.courier, log.status, log.api_sync_status),
			("Purchase Order", "PO-1", "Purchase", "SUP-1", "Pending", "Not Started"),
		)
		self.assertEqual([(d.item_code, d.item_name, d.quantity) for d in log.transit_item_details], [("I1", "Item 1", 5), ("I2", "Item 2", 2)])

	def test_request_log_has_the_rule_values(self):
		log = self.create(create_transit_log_from_rfm, request())
		self.assertEqual((log.reference_doctype, log.reference_name, log.courier), ("Request for Material", "RFM-1", None))
		self.assertEqual([(d.item_code, d.item_name) for d in log.transit_item_details], [("I1", "Item 1"), ("I2", "Requested 2")])

	def test_missing_rules_are_refused(self):
		with patch("frappe.has_permission"), patch("frappe.get_doc") as get_doc, patch(UTILS + "site_rules", return_value=None):
			with self.assertRaises(frappe.ValidationError):
				create_transit_log_from_po("PO-1")
		self.assertEqual(get_doc.call_count, 1)
