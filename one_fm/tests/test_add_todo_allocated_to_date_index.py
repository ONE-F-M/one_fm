import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.add_todo_allocated_to_date_index import execute


class TestAddToDoAllocatedToDateIndex(FrappeTestCase):
	def test_patch_adds_the_index(self):
		execute()
		self.assertTrue(frappe.db.has_index("tabToDo", "allocated_to_date"))

	def test_patch_can_run_twice(self):
		execute()
		# A second run must not raise.
		execute()
		self.assertTrue(frappe.db.has_index("tabToDo", "allocated_to_date"))
