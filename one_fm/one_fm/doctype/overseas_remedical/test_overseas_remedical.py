# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import os

from frappe.model.document import Document
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.overseas_remedical import overseas_remedical
from one_fm.one_fm.doctype.overseas_remedical.overseas_remedical import OverseasRemedical


class TestOverseasRemedical(FrappeTestCase):
	def test_controller_has_no_lifecycle_hooks(self):
		"""The lifecycle lives in the process map and site scripts, not in Python."""
		self.assertTrue(issubclass(OverseasRemedical, Document))
		for hook in ("validate", "on_update", "update_tracker_status"):
			self.assertNotIn(hook, vars(OverseasRemedical), f"{hook} must not be defined on the controller")
			if hook != "update_tracker_status":
				# Not overridden: inherited Document hooks only
				self.assertIs(getattr(OverseasRemedical, hook, None), getattr(Document, hook, None))
		self.assertFalse(hasattr(overseas_remedical, "update_tracker_status"))

	def test_form_script_lives_in_client_script_not_in_file(self):
		"""Client Script "Overseas Remedical v3 - Form" replaces the doctype .js file."""
		folder = os.path.dirname(overseas_remedical.__file__)
		self.assertFalse(os.path.exists(os.path.join(folder, "overseas_remedical.js")))
