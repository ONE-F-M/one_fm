import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.utils import get_item_id_series


class TestItemNumberLookup(FrappeTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		suffix = frappe.generate_hash(length=8)
		self.subitem_group = self._make_group(f"Test Sub {suffix}")
		self.group = self._make_group(f"Test Group {suffix}")

	def test_guest_is_refused(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			frappe.is_whitelisted(get_item_id_series)

	def test_user_without_item_access_is_refused(self):
		user = frappe.new_doc("User")
		user.update({"name": "no-item-access@example.com", "email": "no-item-access@example.com", "enabled": 1})
		user.db_insert()
		frappe.set_user(user.name)
		with self.assertRaises(frappe.PermissionError):
			get_item_id_series(self.subitem_group, self.group)

	def test_highest_number_of_the_group_is_returned(self):
		self.assertEqual(get_item_id_series(self.subitem_group, self.group), "0000")
		self._make_item(self.group, "000004")
		self._make_item(self.group, "000012")
		self.assertEqual(get_item_id_series(self.subitem_group, self.group), "000012")

	def test_groups_with_one_abbreviation_share_the_numbers(self):
		abbreviation = frappe.generate_hash(length=8)
		first = self._make_group(f"First {abbreviation}", abbreviation)
		second = self._make_group(f"Second {abbreviation}", abbreviation)
		self._make_item(first, "000003")
		self._make_item(second, "000021")
		self._make_item(second, "000099", subitem_group=self.group)
		self.assertEqual(get_item_id_series(self.subitem_group, first), "000021")

	def test_quotes_in_group_names_are_plain_text(self):
		self._make_item(self.group, "000007")
		quoted = self._make_group(f"Men's \"Test\" {frappe.generate_hash(length=8)}")
		self._make_item(quoted, "000005")
		self.assertEqual(get_item_id_series(self.subitem_group, quoted), "000005")
		self.assertEqual(get_item_id_series(self.subitem_group, "none' or '1'='1"), "0000")

	def test_new_item_gets_the_next_number(self):
		self._make_item(self.group, "000012")
		item = frappe.new_doc("Item")
		item.update({"item_code": "TEST", "subitem_group": self.subitem_group, "item_group": self.group})
		item.run_method("before_insert")
		self.assertEqual(item.item_id, "000013")

	def _make_group(self, name, abbreviation=None):
		group = frappe.new_doc("Item Group")
		group.update({"name": name, "item_group_name": name, "one_fm_item_group_abbr": abbreviation})
		group.db_insert()
		return group.name

	def _make_item(self, item_group, item_id, subitem_group=None):
		item = frappe.new_doc("Item")
		item.update({
			"name": f"TEST-{frappe.generate_hash(length=10)}",
			"item_group": item_group,
			"subitem_group": subitem_group or self.subitem_group,
			"item_id": item_id,
		})
		item.db_insert()
