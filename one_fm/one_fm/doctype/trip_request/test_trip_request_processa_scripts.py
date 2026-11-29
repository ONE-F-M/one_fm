# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""WI-004783: Trip Request Lifecycle runs in Processa, not in the controller.

TripRequest.on_submit and TripRequest.on_cancel were moved into two Processa map
scripts. These tests mirror the script bodies, which only call the helpers:

    Generate Trip Request Shipments  -> generate_shipments_from_trip_request(doc.name)
    Withdraw Trip Request Shipments  -> remove_unassigned_shipments_for_trip_request(doc.name)

so the behaviour the map relies on stays covered here.
"""

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.transportation_shipment.shipment_generator import (
	generate_shipments_from_trip_request,
	remove_unassigned_shipments_for_trip_request,
)
from one_fm.one_fm.doctype.trip_request.trip_request import TripRequest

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


def generate_script(doc):
	"""Body of the 'Generate Trip Request Shipments' script task."""
	return generate_shipments_from_trip_request(doc.name)


def withdraw_script(doc):
	"""Body of the 'Withdraw Trip Request Shipments' script task."""
	return remove_unassigned_shipments_for_trip_request(doc.name)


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

	def test_submit_and_cancel_alone_make_no_cards(self):
		"""Cards now come only from the map's script task, not from the document events."""
		doc = self.make_trip_request()
		doc.submit()
		self.assertFalse(self.cards(doc))

		doc.cancel()
		self.assertFalse(self.cards(doc))

	# -- Generate Trip Request Shipments ---------------------------------------

	def test_company_fleet_makes_one_outward_and_one_return_card_per_camp(self):
		doc = self.make_trip_request()

		result = generate_script(doc)

		self.assertEqual(result["errors"], 0)
		self.assertEqual(result["created"], 4)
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

		self.assertEqual(result["errors"], 0)
		self.assertEqual(
			{(c.accommodation, c.trip_direction) for c in self.cards(doc)},
			{(CAMP_A, "Outward"), (CAMP_B, "Outward")},
		)

	def test_non_company_fleet_makes_no_cards(self):
		doc = self.make_trip_request(method="Taxi")

		result = generate_script(doc)

		self.assertEqual(result["created"], 0)
		self.assertFalse(self.cards(doc))

	def test_a_rerun_creates_no_duplicates(self):
		doc = self.make_trip_request()

		generate_script(doc)
		first = {c.name for c in self.cards(doc)}
		again = generate_script(doc)

		self.assertEqual(again["errors"], 0)
		self.assertEqual(again["created"], 0)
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
		self.assertEqual(mine["errors"], 0, msg=str(mine))
		self.assertEqual(theirs["errors"], 0, msg=str(theirs))

		withdraw_script(doc)

		self.assertFalse(self.cards(doc))
		self.assertEqual(len(self.cards(other)), 4, msg=f"{mine} {theirs}")
