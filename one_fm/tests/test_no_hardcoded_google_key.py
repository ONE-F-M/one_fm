import re

import frappe
from frappe.tests.utils import FrappeTestCase


class TestNoHardcodedGoogleKey(FrappeTestCase):
	def test_public_pages_hold_no_google_key(self):
		for path in ("public/faq/js/main.js", "templates/pages/landing_page.html"):
			with open(frappe.get_app_path("one_fm", path)) as source:
				self.assertIsNone(re.search(r"AIza[0-9A-Za-z_-]{35}", source.read()), path)
