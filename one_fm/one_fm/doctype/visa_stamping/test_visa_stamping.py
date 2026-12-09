# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

# import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.visa_stamping.visa_stamping import VisaStamping


class TestVisaStamping(FrappeTestCase):
	def test_controller_has_no_lifecycle_hooks(self):
		"""The Visa Stamping logic now lives in site scripts and the Processa map."""
		for name in ("validate", "update_tracker_status", "on_update"):
			self.assertNotIn(name, vars(VisaStamping), f"{name} must not be defined on the controller")
