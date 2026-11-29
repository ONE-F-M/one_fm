# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Trip Request Lifecycle process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.trip_request.trip_request import TripRequest

# The Processa engine commits when an instance starts on insert; keep the test records
# inside the rolled-back transaction.
NO_COMMIT = patch("frappe.db.commit")

SCRIPTS = {
	"Generate Trip Request Shipments": """# Runs right after Set Submitted, in place of the old Trip Request on_submit.
# Splits the request into Transportation Shipment cards by accommodation camp: an Outward and a
# Return card per camp, or one combined Outward card when Vehicle Retention is ticked. Drivers and
# passengers with no camp get no card. Only Company Fleet requests make cards; any other method
# removes this request's Unassigned cards. Cards already Assigned to a Route Plan are not touched.
# Safe to retry: each card is keyed by request, camp and direction, so a rerun refreshes it.
# A card that fails is logged ("Trip Request Shipment Split Error") and counted in shipments_errors.
from one_fm.one_fm.doctype.transportation_shipment.shipment_generator import generate_shipments_from_trip_request

summary = generate_shipments_from_trip_request(doc.name)
for key in ("created", "updated", "deleted", "errors"):
	result["shipments_" + key] = frappe.utils.cint(summary.get(key))
""",
	"Withdraw Trip Request Shipments": """# Runs right after Set Cancelled, in place of the old Trip Request on_cancel.
# Deletes this request's cards that are still Unassigned. Cards already Assigned to a Route Plan
# stay, so a cancelled request never pulls a card out from under a planned vehicle.
# Safe to retry: a second run finds nothing left to delete.
from one_fm.one_fm.doctype.transportation_shipment.shipment_generator import remove_unassigned_shipments_for_trip_request

result["shipments_deleted"] = frappe.utils.cint(remove_unassigned_shipments_for_trip_request(doc.name))
""",
}

CAMP_A = "_Test TRQ Script Camp A"
CAMP_B = "_Test TRQ Script Camp B"
DESTINATION = "_Test TRQ Script Destination"


def _raw_insert(doctype, name, **values):
	"""Insert a bare link target, bypassing its controller."""
	if frappe.db.exists(doctype, name):
		return name

	doc = frappe.new_doc(doctype)
	doc.name = name
	doc.update(values)
	doc.db_insert()
	return name


def setUpModule():
	NO_COMMIT.start()


def tearDownModule():
	NO_COMMIT.stop()


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": "Trip Request",
		"context_docname": doc.name,
		"bpmn_id": "test",
	}
	with patch("frappe.msgprint"):
		exec(SCRIPTS[script_name], namespace)
	return result


def generate_script(doc):
	return run("Generate Trip Request Shipments", doc)


def withdraw_script(doc):
	return run("Withdraw Trip Request Shipments", doc)["shipments_deleted"]


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestTripRequestProcessaScripts(FrappeTestCase):
	def setUp(self):
		super().setUp()
		_raw_insert("Accommodation", CAMP_A)
		_raw_insert("Accommodation", CAMP_B)
		_raw_insert("Location", DESTINATION, location_name=DESTINATION)
		# Bare Employee rows: they are only link targets here, and make_employee needs a
		# Department, a default Company and a user that the sandbox database may not have.
		self.employees = [
			_raw_insert(
				"Employee", f"_T-TRQ-SCRIPT-EMP-{i}",
				first_name=f"TRQ Script {i}", employee_name=f"TRQ Script {i}", status="Active",
			)
			for i in range(1, 4)
		]

	def make_trip_request(self, method="Company Fleet", retention=0):
		"""Insert a Trip Request: two passengers in camp A, one in camp B."""
		camps = [CAMP_A, CAMP_A, CAMP_B]
		doc = frappe.get_doc({
			"doctype": "Trip Request",
			"from_date": "2026-08-01",
			"to_date": "2026-08-02",
			"departure_time": "08:00:00",
			"return_time": "11:00:00",
			"transportation_method": method,
			"vehicle_retention": retention,
			"destination_location": DESTINATION,
			"transport_request_passenger": [
				{"employee_id": emp, "accommodation_camp": camp}
				for emp, camp in zip(self.employees, camps)
			],
		})
		doc.insert(ignore_permissions=True)
		return doc

	def cards(self, doc, **filters):
		return frappe.get_all(
			"Transportation Shipment",
			filters={"source_doctype": "Trip Request", "source_docname": doc.name, **filters},
			fields=["name", "accommodation", "trip_direction", "status"],
		)

	# -- the controller no longer owns the lifecycle ---------------------------

	def test_controller_no_longer_defines_submit_and_cancel_hooks(self):
		self.assertNotIn("on_submit", TripRequest.__dict__)
		self.assertNotIn("on_cancel", TripRequest.__dict__)

	# -- Generate Trip Request Shipments ---------------------------------------

	def test_company_fleet_makes_one_outward_and_one_return_card_per_camp(self):
		doc = self.make_trip_request()

		result = generate_script(doc)

		self.assertEqual(result["shipments_errors"], 0)
		self.assertEqual(result["shipments_created"], 4)
		self.assertEqual(
			{(c.accommodation, c.trip_direction) for c in self.cards(doc)},
			{
				(CAMP_A, "Outward"),
				(CAMP_A, "Return"),
				(CAMP_B, "Outward"),
				(CAMP_B, "Return"),
			},
		)

	def test_vehicle_retention_makes_one_outward_card_per_camp(self):
		doc = self.make_trip_request(retention=1)

		result = generate_script(doc)

		self.assertEqual(result["shipments_errors"], 0)
		self.assertEqual(
			{(c.accommodation, c.trip_direction) for c in self.cards(doc)},
			{(CAMP_A, "Outward"), (CAMP_B, "Outward")},
		)

	def test_non_company_fleet_makes_no_cards(self):
		doc = self.make_trip_request(method="Taxi")

		result = generate_script(doc)

		self.assertEqual(result["shipments_created"], 0)
		self.assertFalse(self.cards(doc))

	def test_a_rerun_creates_no_duplicates(self):
		doc = self.make_trip_request()

		generate_script(doc)
		first = {c.name for c in self.cards(doc)}
		again = generate_script(doc)

		self.assertEqual(again["shipments_errors"], 0)
		self.assertEqual(again["shipments_created"], 0)
		self.assertEqual({c.name for c in self.cards(doc)}, first)
		self.assertEqual(len(first), 4)

	# -- Withdraw Trip Request Shipments ---------------------------------------

	def test_withdraw_deletes_the_unassigned_cards(self):
		doc = self.make_trip_request()
		generate_script(doc)

		deleted = withdraw_script(doc)

		self.assertEqual(deleted, 4)
		self.assertFalse(self.cards(doc))

	def test_withdraw_deletes_only_unassigned_cards(self):
		doc = self.make_trip_request()
		generate_script(doc)
		assigned = self.cards(doc)[0].name
		frappe.db.set_value("Transportation Shipment", assigned, "status", "Assigned")

		deleted = withdraw_script(doc)

		self.assertEqual(deleted, 3)
		left = self.cards(doc)
		self.assertEqual([c.name for c in left], [assigned])
		self.assertEqual(left[0].status, "Assigned")

	def test_withdraw_leaves_other_requests_cards_alone(self):
		doc = self.make_trip_request()
		other = self.make_trip_request()
		self.assertNotEqual(doc.name, other.name)
		mine = generate_script(doc)
		theirs = generate_script(other)
		self.assertEqual(mine["shipments_errors"], 0, msg=str(mine))
		self.assertEqual(theirs["shipments_errors"], 0, msg=str(theirs))

		withdraw_script(doc)

		self.assertFalse(self.cards(doc))
		self.assertEqual(len(self.cards(other)), 4, msg=f"{mine} {theirs}")
