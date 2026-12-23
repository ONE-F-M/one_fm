import frappe
from frappe.modules.patch_handler import get_patches_from_app
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.employee_checkin import get_employee_checkin_custom_fields
from one_fm.custom.custom_field.shift_assignment import get_shift_assignment_custom_fields
from one_fm.patches.v15_0.add_checkin_and_shift_assignment_lookup_indexes import INDEXES, execute


class TestAddCheckinAndShiftAssignmentLookupIndexes(FrappeTestCase):
	def test_patch_adds_the_indexes(self):
		execute()
		self.assert_indexes()

	def test_patch_can_run_twice(self):
		execute()
		execute()
		self.assert_indexes()

	def assert_indexes(self):
		for doctype, fieldname in INDEXES:
			self.assertTrue(
				frappe.db.has_index(f"tab{doctype}", f"{fieldname}_index"), f"{doctype} {fieldname}"
			)

	def test_patch_is_registered(self):
		patches = [line.split()[0] for line in get_patches_from_app("one_fm")]
		self.assertIn("one_fm.patches.v15_0.add_checkin_and_shift_assignment_lookup_indexes", patches)

	def test_a_new_site_gets_the_indexes_from_the_field_definitions(self):
		definitions = {**get_employee_checkin_custom_fields(), **get_shift_assignment_custom_fields()}
		for doctype, fieldname in INDEXES:
			field = next(field for field in definitions[doctype] if field["fieldname"] == fieldname)
			self.assertEqual(field.get("search_index"), 1, f"{doctype} {fieldname}")
