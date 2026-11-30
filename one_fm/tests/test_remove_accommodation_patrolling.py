import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0 import remove_accommodation_patrolling

PATCH = "one_fm.patches.v15_0.remove_accommodation_patrolling"
SERIES = "ACC-PATROL-2026-01-01"
PROCESS = "Accommodation Patrolling"


class TestRemoveAccommodationPatrolling(FrappeTestCase):
	"""The patch's table drop is DDL and commits; run on a throwaway site."""

	def _processa_installed(self):
		return frappe.db.table_exists("BPMN Process Model") and frappe.db.table_exists("Process")

	def _make_leftovers(self):
		if not frappe.db.exists("Series", SERIES):
			Series = frappe.qb.DocType("Series")
			frappe.qb.into(Series).columns(Series.name, Series.current).insert(SERIES, 1).run()
		if self._processa_installed():
			# As on production: the group Process holds the other two.
			for name, parent, is_group in (
				(PROCESS, None, 1),
				(f"{PROCESS} Lifecycle", PROCESS, 0),
				(f"{PROCESS} Creation", PROCESS, 0),
			):
				if not frappe.db.exists("Process", name):
					frappe.get_doc(
						{"doctype": "Process", "process_name": name, "parent_process": parent, "is_group": is_group}
					).insert(ignore_permissions=True, ignore_mandatory=True)

	def test_patch_removes_doctypes_tables_and_leftovers(self):
		self._make_leftovers()
		self.assertTrue(frappe.db.exists("Series", SERIES))

		remove_accommodation_patrolling.execute()

		for name in remove_accommodation_patrolling.DOCTYPES:
			self.assertIsNone(frappe.db.exists("DocType", name), name)
			self.assertIs(frappe.db.table_exists(name), False, name)
		self.assertFalse(frappe.db.exists("Series", SERIES))
		if self._processa_installed():
			for name in remove_accommodation_patrolling.PROCESS_NAMES:
				self.assertFalse(frappe.db.exists("Process", name), name)

	def test_patch_is_idempotent(self):
		self._make_leftovers()
		remove_accommodation_patrolling.execute()
		remove_accommodation_patrolling.execute()

	def test_only_the_two_doctypes_are_in_scope(self):
		self.assertEqual(
			remove_accommodation_patrolling.DOCTYPES,
			("Accommodation Patrolling Checklist", "Accommodation Patrolling"),
		)

	def test_patch_is_registered_in_post_model_sync(self):
		with open(frappe.get_app_path("one_fm", "patches.txt")) as f:
			pre, post = f.read().split("[post_model_sync]", 1)

		def patch_names(block):
			return [line.split("#", 1)[0].strip() for line in block.splitlines()]

		self.assertIn(PATCH, patch_names(post))
		self.assertNotIn(PATCH, patch_names(pre))
