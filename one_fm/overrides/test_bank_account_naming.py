# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""Bank Account names stay unique for same-name holders at the same bank (WI-006559).

Background (HD 1996880): ERPNext names a Bank Account "<account_name> - <bank>". When a
new employee shared the full name and bank of an existing employee, the onboarding
Bank Account step died with DuplicateEntryError and the process lost its buttons.

The tests run Frappe's real naming path (set_new_name: controller autoname, then the
one_fm doc_events hook) without inserting the new account, so no Processa map starts.
The clashing accounts are written with db_insert for the same reason.
"""

import frappe
from frappe.model.naming import set_new_name
from frappe.tests.utils import FrappeTestCase

BANK = "_Test WI6559 Bank"
HOLDER = "_Test Same Name Holder"


def seed_account(name, account_name=HOLDER):
	"""Write an existing Bank Account row under an exact name, without any hooks."""
	doc = frappe.new_doc("Bank Account")
	doc.name = name
	doc.account_name = account_name
	doc.bank = BANK
	doc.db_insert()


def new_account(**values):
	doc = frappe.new_doc("Bank Account")
	doc.account_name = HOLDER
	doc.bank = BANK
	doc.update(values)
	set_new_name(doc)
	return doc


class TestBankAccountNaming(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		if not frappe.db.exists("Bank", BANK):
			frappe.get_doc({"doctype": "Bank", "bank_name": BANK, "bank_code": "WI6559"}).insert(
				ignore_permissions=True
			)

	def tearDown(self):
		frappe.db.rollback()

	def test_standard_name_when_free(self):
		"""No clash: the ERPNext name is kept untouched."""
		self.assertEqual(new_account().name, f"{HOLDER} - {BANK}")

	def test_clash_without_party_uses_counter(self):
		seed_account(f"{HOLDER} - {BANK}")
		self.assertEqual(new_account().name, f"{HOLDER} 2 - {BANK}")

	def test_counter_skips_taken_numbers(self):
		seed_account(f"{HOLDER} - {BANK}")
		seed_account(f"{HOLDER} 2 - {BANK}")
		self.assertEqual(new_account().name, f"{HOLDER} 3 - {BANK}")

	def test_clash_is_case_insensitive(self):
		"""The HD 1996880 clash was upper case against title case."""
		seed_account(f"{HOLDER.upper()} - {BANK}", account_name=HOLDER.upper())
		self.assertEqual(new_account().name, f"{HOLDER} 2 - {BANK}")

	def test_account_name_is_not_changed(self):
		seed_account(f"{HOLDER} - {BANK}")
		doc = new_account()
		self.assertEqual(doc.account_name, HOLDER)

	def test_employee_clash_uses_employee_id(self):
		employee = frappe.db.get_value(
			"Employee", {"employee_id": ["is", "set"]}, ["name", "employee_id"], as_dict=True
		)
		if not employee:
			self.skipTest("no Employee with an employee_id on this site")

		seed_account(f"{HOLDER} - {BANK}")
		doc = new_account(party_type="Employee", party=employee.name)
		self.assertEqual(doc.name, f"{HOLDER} {employee.employee_id} - {BANK}")

		seed_account(doc.name)
		doc = new_account(party_type="Employee", party=employee.name)
		self.assertEqual(doc.name, f"{HOLDER} {employee.employee_id} 2 - {BANK}")

	def test_non_employee_party_uses_party_name(self):
		seed_account(f"{HOLDER} - {BANK}")
		doc = new_account(party_type="Supplier", party="_Test WI6559 Supplier")
		self.assertEqual(doc.name, f"{HOLDER} _Test WI6559 Supplier - {BANK}")
