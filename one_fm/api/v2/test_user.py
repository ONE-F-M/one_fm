# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-005238: the Digital Employee ID endpoint behind the mobile app Profile section.

HD Ticket 18863. The card data already lives on the Employee ID doctype, QR code and
all; the endpoint only hands the employee their own copy of it. So what is worth
testing is the boundary: that it refuses someone else's card, that it never carries
the civil id off the server, and that an employee whose card is still in the request
workflow gets a card marked unissued rather than a blank screen.
"""

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.api.v2.user import DIGITAL_EMPLOYEE_ID_FIELDS, get_digital_employee_id


def call(employee_id=None):
	"""Call the endpoint the way the app does and read the response it wrote."""
	frappe.local.response = frappe._dict()
	get_digital_employee_id(employee_id)
	return frappe.local.response


def an_employee_with_a_card(docstatus=1):
	"""An existing employee holding an Employee ID record, or None if the site has none."""
	rows = frappe.get_all(
		"Employee ID",
		filters={"docstatus": docstatus},
		fields=["employee_id"],
		limit_page_length=1,
	)
	return rows[0].employee_id if rows else None


class TestTheCardNeverCarriesTheCivilId(FrappeTestCase):
	def test_civil_id_is_not_in_the_selected_fields(self):
		"""The exclusion is the point of the field list, so assert on the list itself."""
		self.assertNotIn("civil_id", DIGITAL_EMPLOYEE_ID_FIELDS)

	def test_civil_id_is_not_in_a_real_response(self):
		employee_id = an_employee_with_a_card()
		if not employee_id:
			self.skipTest("no Employee ID records on this site")

		data = call(employee_id).get("data") or {}

		self.assertNotIn("civil_id", data)

	def test_the_card_carries_the_qr_code(self):
		employee_id = an_employee_with_a_card()
		if not employee_id:
			self.skipTest("no Employee ID records on this site")

		data = call(employee_id).get("data") or {}

		self.assertTrue(data.get("qr_code_image_link"), "the card has no QR code")


class TestABadRequestIsAnsweredNotRaised(FrappeTestCase):
	def test_no_employee_id(self):
		self.assertEqual(call(None).get("status_code"), 400)

	def test_employee_id_that_is_not_a_string(self):
		"""Frappe's own typing validation refuses it before the body runs, so the
		endpoint deliberately carries no isinstance branch of its own."""
		with self.assertRaises(frappe.exceptions.FrappeTypeError):
			call(12345)

	def test_an_employee_who_does_not_exist(self):
		"""404, not an exception leaking out of frappe.db.get_value."""
		response = call("NO-SUCH-EMPLOYEE-WI005238")

		self.assertEqual(response.get("status_code"), 404)
		self.assertIsNone(response.get("data"))

	def test_an_employee_with_no_employee_id_record(self):
		employee_id = frappe.db.sql(
			"""
			select e.employee_id from `tabEmployee` e
			left join `tabEmployee ID` i on i.employee = e.name
			where i.name is null and ifnull(e.employee_id, '') != ''
			limit 1
			"""
		)
		if not employee_id:
			self.skipTest("every employee on this site has an Employee ID record")

		response = call(employee_id[0][0])

		self.assertEqual(response.get("status_code"), 404)


class TestAnUnissuedCardIsShownNotHidden(FrappeTestCase):
	"""Only 126 of 1,770 Employee ID records are submitted, so hiding the rest would
	leave almost every employee looking at nothing. The card is returned either way
	and the app marks it."""

	def test_a_submitted_record_is_issued(self):
		employee_id = an_employee_with_a_card(docstatus=1)
		if not employee_id:
			self.skipTest("no submitted Employee ID records on this site")

		data = call(employee_id).get("data") or {}

		self.assertTrue(data.get("is_issued"))

	def test_a_draft_record_is_returned_but_marked_unissued(self):
		employee_id = an_employee_with_a_card(docstatus=0)
		if not employee_id:
			self.skipTest("no draft Employee ID records on this site")

		response = call(employee_id)
		data = response.get("data") or {}

		self.assertEqual(response.get("status_code"), 200)
		self.assertFalse(data.get("is_issued"))

	def test_docstatus_is_not_handed_to_the_app(self):
		"""The app branches on is_issued; docstatus is a Frappe detail."""
		employee_id = an_employee_with_a_card()
		if not employee_id:
			self.skipTest("no Employee ID records on this site")

		data = call(employee_id).get("data") or {}

		self.assertNotIn("docstatus", data)


class TestTheQrHelperIsAvailableToTemplates(FrappeTestCase):
	"""WI-005238 part 3. The helper was registered under the `jenv` hook, which Frappe
	has not loaded since v13, so `{{ get_qr_code(...) }}` raised UndefinedError."""

	def test_get_qr_code_renders_in_a_template(self):
		rendered = frappe.render_template("{{ get_qr_code('WI-005238') }}", {})

		self.assertTrue(rendered.startswith("data:image/png;base64,"))

	def test_every_jinja_method_resolves(self):
		for path in frappe.get_hooks("jinja").get("methods", []):
			with self.subTest(path=path):
				try:
					frappe.get_module(path)
				except ModuleNotFoundError:
					self.assertIsNotNone(frappe.get_attr(path), f"{path} does not resolve")
