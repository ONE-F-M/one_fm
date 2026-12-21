import unittest
from unittest.mock import patch

import frappe
from frappe.desk.form.load import getdoc
from frappe.desk.listview import get_group_by_count
from frappe.desk.reportview import get as reportview_get
from frappe.desk.reportview import get_count as reportview_get_count
from frappe.desk.search import search_link
from frappe.permissions import can_export, has_permission
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

from one_fm.one_fm.doctype.temporary_access_request.access import (
	clear_grant_cache,
	get_granting_tar,
	sync_temporary_access,
)

REQUESTER = "tar.requester@example.com"
APPROVER = "tar.approver@example.com"
OTHER = "tar.other@example.com"


def make_user(email: str) -> str:
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": email.split("@")[0],
				"user_type": "System User",
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)
	return email


def link_employee(employee: str, user: str):
	# Link first, then add roles: HRMS strips "Employee" from a user no Employee points at.
	frappe.db.set_value("Employee", employee, "user_id", user, update_modified=False)
	frappe.get_doc("User", user).add_roles("Employee")


def make_brand(name: str) -> str:
	if not frappe.db.exists("Brand", name):
		frappe.get_doc({"doctype": "Brand", "brand": name}).insert(ignore_permissions=True)
	return name


def get_or_make_employees(count: int) -> list[str]:
	"""Active Employees for the test, created only when the site has fewer than count.

	New ones are inserted as bare rows (db_insert) on purpose. The TAR code only reads an
	Employee's user_id, reports_to and status, while a full insert runs the one_fm Employee
	override: its after_insert creates a user, an employee ID and more, and its validate fails on
	sites without the legacy one_fm_fourth_name_in_arabic field. The rows are rolled back with
	the rest of the test data."""
	employees = frappe.get_all(
		"Employee", filters={"status": "Active"}, pluck="name", order_by="creation desc", limit=count
	)
	for i in range(len(employees), count):
		name = f"_T-TAR-EMP-{i + 1:04d}"
		if not frappe.db.exists("Employee", name):
			frappe.get_doc(
				{
					"doctype": "Employee",
					"name": name,
					"first_name": f"TAR Test {i + 1}",
					"employee_name": f"TAR Test {i + 1}",
					"status": "Active",
					"gender": "Female",
					"date_of_birth": "1990-01-01",
					"date_of_joining": "2020-01-01",
				}
			).db_insert()
		employees.append(name)
	return employees


def get_or_make_departments(count: int) -> list[str]:
	"""Leaf Departments for the test, created only when the site has fewer than count. These go
	through the normal insert so the department tree (used by User Permissions) stays right."""
	departments = frappe.get_all("Department", filters={"is_group": 0}, pluck="name", limit=count)
	if len(departments) >= count:
		return departments

	company = frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")
	if not company:
		raise unittest.SkipTest("needs a Company on the test site to create Departments")

	for i in range(len(departments), count):
		department_name = f"_Test TAR Department {i + 1}"
		name = frappe.db.get_value("Department", {"department_name": department_name, "company": company})
		if not name:
			name = (
				frappe.get_doc(
					{
						"doctype": "Department",
						"department_name": department_name,
						"department_code": f"TTAR{i + 1}",
						"company": company,
					}
				)
				.insert(ignore_permissions=True)
				.name
			)
		departments.append(name)
	return departments


def make_tar(employee: str, items: list, valid_till: str | None = None, submit: bool = True, status: str = "Approved"):
	tar = frappe.get_doc(
		{
			"doctype": "Temporary Access Request",
			"employee": employee,
			"valid_till": valid_till or add_days(today(), 10),
			"reason": "Test",
			"temporary_access_request_item": [{"document_type": dt, "document_name": dn} for dt, dn in items],
		}
	).insert(ignore_permissions=True)
	if submit:
		tar.submit()
		# The BPMN map writes status this way, so no document event fires.
		frappe.db.set_value("Temporary Access Request", tar.name, "status", status, update_modified=False)
	return tar


class TestTemporaryAccessRequest(FrappeTestCase):
	# FrappeTestCase rolls back only once, after the whole class. Fixtures are made once here and
	# every test runs inside a savepoint that tearDown rolls back.

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.enqueue_patch = patch("frappe.enqueue")
		cls.enqueue_patch.start()
		cls.addClassCleanup(cls.enqueue_patch.stop)

		cls.requester_employee, cls.approver_employee, cls.other_employee = get_or_make_employees(3)

		for user in (REQUESTER, APPROVER, OTHER):
			make_user(user)
		link_employee(cls.requester_employee, REQUESTER)
		link_employee(cls.approver_employee, APPROVER)
		link_employee(cls.other_employee, OTHER)
		frappe.db.set_value("Employee", cls.requester_employee, "reports_to", cls.approver_employee)

		# Brand: the Employee role has no read on it at all.
		cls.brand = make_brand("_Test TAR Brand Granted")
		cls.other_brand = make_brand("_Test TAR Brand Hidden")

		# Department: readable through the role, but a User Permission hides the target.
		cls.department, cls.allowed_department = get_or_make_departments(2)
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": REQUESTER,
				"allow": "Department",
				"for_value": cls.allowed_department,
				"apply_to_all_doctypes": 1,
			}
		).insert(ignore_permissions=True)
		frappe.clear_cache(user=REQUESTER)

	def setUp(self):
		frappe.db.savepoint("tar_test")
		self.enqueue = frappe.enqueue
		self.enqueue.reset_mock()
		clear_grant_cache()
		with self.set_user(REQUESTER):
			self.assertFalse(has_permission("Brand", "read", self.brand, raise_exception=False))
			self.assertFalse(has_permission("Department", "read", self.department, raise_exception=False))

	def tearDown(self):
		frappe.db.rollback(save_point="tar_test")
		clear_grant_cache()
		frappe.set_user("Administrator")

	def grant_all(self):
		tar = make_tar(self.requester_employee, [("Brand", self.brand), ("Department", self.department)])
		sync_temporary_access()
		return tar

	def assert_reads(self, user: str, doctype: str, docname: str, expected: bool):
		with self.set_user(user):
			if expected:
				getdoc(doctype, docname)
			else:
				self.assertRaises(frappe.PermissionError, getdoc, doctype, docname)

	def report_names(self, doctype: str) -> list:
		frappe.local.form_dict = frappe._dict(
			doctype=doctype, fields=frappe.as_json([f"`tab{doctype}`.`name`"]), filters="[]", page_length=500
		)
		result = reportview_get()
		return [row[0] for row in result.get("values", [])] if result else []

	def report_count(self, doctype: str) -> int:
		frappe.local.form_dict = frappe._dict(doctype=doctype, filters="[]")
		return reportview_get_count()

	def test_read_select_report_on_granted_documents(self):
		self.grant_all()

		for doctype, docname in (("Brand", self.brand), ("Department", self.department)):
			self.assert_reads(REQUESTER, doctype, docname, True)
			with self.set_user(REQUESTER):
				values = [r["value"] for r in search_link(doctype, docname)]
				self.assertIn(docname, values, f"{doctype} not selectable")

		with self.set_user(REQUESTER):
			self.assertEqual(self.report_names("Brand"), [self.brand])
			self.assertEqual(self.report_count("Brand"), 1)
			self.assertIn(self.department, self.report_names("Department"))
			brand_counts = get_group_by_count("Brand", "[]", "owner")
			self.assertEqual(sum(row["count"] for row in brand_counts), 1)

	def test_other_documents_stay_hidden(self):
		self.grant_all()
		self.assert_reads(REQUESTER, "Brand", self.other_brand, False)
		with self.set_user(REQUESTER):
			self.assertNotIn(self.other_brand, self.report_names("Brand"))
			self.assertNotIn(self.other_brand, [r["value"] for r in search_link("Brand", "_Test TAR Brand")])

	def test_no_other_rights(self):
		self.grant_all()
		with self.set_user(REQUESTER):
			for ptype in ("write", "create", "submit", "cancel", "delete", "share", "import"):
				self.assertFalse(has_permission("Brand", ptype, self.brand, raise_exception=False), ptype)
			self.assertFalse(can_export("Brand"))
			brand = frappe.get_doc("Brand", self.brand)
			self.assertRaises(frappe.PermissionError, brand.run_method, "before_print", None)

	def test_print_unchanged_for_users_without_a_grant(self):
		self.grant_all()
		brand = frappe.get_doc("Brand", self.brand)
		with self.set_user(OTHER):
			brand.run_method("before_print", None)

	def test_states_that_grant_nothing(self):
		make_tar(self.requester_employee, [("Brand", self.brand)], submit=False)
		make_tar(self.requester_employee, [("Brand", self.brand)], status="Pending")
		make_tar(self.requester_employee, [("Brand", self.brand)], status="Rejected")
		make_tar(self.requester_employee, [("Brand", self.brand)], status="Expired")
		cancelled = make_tar(self.requester_employee, [("Brand", self.brand)])
		cancelled.reload()
		cancelled.cancel()
		sync_temporary_access()
		self.assert_reads(REQUESTER, "Brand", self.brand, False)

	def test_access_stops_after_valid_till(self):
		tar = self.grant_all()
		self.assert_reads(REQUESTER, "Brand", self.brand, True)
		frappe.db.set_value("Temporary Access Request", tar.name, "valid_till", add_days(today(), -1))
		result = sync_temporary_access()
		self.assertEqual(result["revoked"], 2)
		self.assert_reads(REQUESTER, "Brand", self.brand, False)
		self.assertFalse(frappe.db.exists("DocShare", {"user": REQUESTER, "share_doctype": "Brand"}))

	def test_cancel_and_delete_revoke(self):
		tar = self.grant_all()
		tar.reload()
		tar.cancel()
		self.enqueue.assert_called()
		tar.reload()
		frappe.delete_doc("Temporary Access Request", tar.name)
		self.assert_reads(REQUESTER, "Brand", self.brand, False)

	def test_approver_and_others_get_nothing(self):
		self.grant_all()
		self.assert_reads(APPROVER, "Brand", self.brand, False)
		self.assert_reads(OTHER, "Brand", self.brand, False)

	def test_manual_share_is_never_changed(self):
		manual = frappe.get_doc(
			{
				"doctype": "DocShare",
				"user": REQUESTER,
				"share_doctype": "Brand",
				"share_name": self.brand,
				"read": 1,
				"write": 1,
			}
		)
		manual.flags.ignore_share_permission = True
		manual.insert(ignore_permissions=True)

		tar = self.grant_all()
		self.assertEqual(frappe.db.count("DocShare", {"user": REQUESTER, "share_name": self.brand}), 1)
		frappe.db.set_value("Temporary Access Request", tar.name, "valid_till", add_days(today(), -1))
		sync_temporary_access()

		manual.reload()
		self.assertEqual((manual.read, manual.write), (1, 1))

	def test_overlapping_requests(self):
		first = make_tar(self.requester_employee, [("Brand", self.brand)])
		second = make_tar(self.requester_employee, [("Brand", self.brand)])
		sync_temporary_access()
		self.assertEqual(frappe.db.count("DocShare", {"user": REQUESTER, "share_doctype": "Brand"}), 1)

		frappe.db.set_value("Temporary Access Request", first.name, "valid_till", add_days(today(), -1))
		sync_temporary_access()
		self.assert_reads(REQUESTER, "Brand", self.brand, True)

		frappe.db.set_value("Temporary Access Request", second.name, "valid_till", add_days(today(), -1))
		sync_temporary_access()
		self.assert_reads(REQUESTER, "Brand", self.brand, False)

	def test_later_request_keeps_track_of_the_share_after_the_first_is_deleted(self):
		first = make_tar(self.requester_employee, [("Brand", self.brand)])
		sync_temporary_access()
		second = make_tar(self.requester_employee, [("Brand", self.brand)])
		sync_temporary_access()

		first.reload()
		first.cancel()
		first.reload()
		frappe.delete_doc("Temporary Access Request", first.name)
		self.assert_reads(REQUESTER, "Brand", self.brand, True)

		frappe.db.set_value("Temporary Access Request", second.name, "valid_till", add_days(today(), -1))
		sync_temporary_access()
		self.assert_reads(REQUESTER, "Brand", self.brand, False)

	def test_approver_submit_like_the_map(self):
		tar = make_tar(self.requester_employee, [("Brand", self.brand)], submit=False)
		self.assertEqual(tar.approver, APPROVER)
		with self.set_user(APPROVER):
			doc = frappe.get_doc("Temporary Access Request", tar.name)
			doc.workflow_state = "Approved"
			doc.submit()
		self.assertEqual(frappe.db.get_value("Temporary Access Request", tar.name, "docstatus"), 1)

	def test_read_is_logged_only_when_access_comes_from_the_tar(self):
		tar = self.grant_all()
		filters = {"user": REQUESTER, "reference_document": self.brand, "method": "Temporary Access Request"}
		with self.set_user(REQUESTER):
			self.assertEqual(get_granting_tar(frappe.get_doc("Brand", self.brand)), tar.name)
			getdoc("Brand", self.brand)
		self.assertTrue(frappe.db.exists("Access Log", {**filters, "filters": tar.name}))

		with self.set_user(OTHER):
			self.assertIsNone(get_granting_tar(frappe.get_doc("Brand", self.brand)))

	def test_missing_tables_do_not_break_form_load_or_print(self):
		import pymysql
		from pymysql.constants import ER

		from one_fm.one_fm.doctype.temporary_access_request import access

		missing = pymysql.err.ProgrammingError(ER.NO_SUCH_TABLE, "Table 'tabTemporary Access Request Item' doesn't exist")
		brand = frappe.get_doc("Brand", self.brand)
		with patch.object(access, "_build_grant_map", side_effect=missing), self.set_user(REQUESTER):
			self.assertIsNone(get_granting_tar(brand))
			access.log_read_through_tar(brand)
			access.deny_print_through_tar(brand)
		self.assertIsNone(frappe.cache.get_value(access.CACHE_KEY), "a failed build must not be cached")

		with patch.object(access, "get_live_grants", side_effect=missing):
			self.assertEqual(sync_temporary_access(), {"granted": 0, "revoked": 0})

	def test_concurrent_sync_waits_for_the_lock(self):
		from one_fm.one_fm.doctype.temporary_access_request import access

		make_tar(self.requester_employee, [("Brand", self.brand)])
		held = frappe.cache.lock(frappe.cache.make_key(access.SYNC_LOCK), timeout=30)
		self.assertTrue(held.acquire(blocking=False))
		try:
			with patch.object(access, "SYNC_LOCK_WAIT", 0.2):
				self.assertTrue(sync_temporary_access().get("skipped"))
			self.assertFalse(frappe.db.exists("DocShare", {"user": REQUESTER, "share_name": self.brand}))
		finally:
			held.release()

		self.assertEqual(sync_temporary_access()["granted"], 1)
		self.assertEqual(sync_temporary_access()["granted"], 0)
		self.assertEqual(frappe.db.count("DocShare", {"user": REQUESTER, "share_name": self.brand}), 1)

	def test_deleting_a_request_never_grants_outside_the_lock(self):
		# A live TAR still waiting for its first sync must not be granted by another TAR's delete,
		# which runs unlocked inside the user's transaction.
		synced = make_tar(self.requester_employee, [("Brand", self.other_brand)])
		sync_temporary_access()
		make_tar(self.requester_employee, [("Brand", self.brand)])  # live, not synced yet

		synced.reload()
		synced.cancel()
		synced.reload()
		frappe.delete_doc("Temporary Access Request", synced.name)

		self.assertFalse(frappe.db.exists("DocShare", {"user": REQUESTER, "share_name": self.other_brand}))
		self.assertFalse(frappe.db.exists("DocShare", {"user": REQUESTER, "share_name": self.brand}))
		self.assertEqual(sync_temporary_access()["granted"], 1)  # the next locked run grants it

	def test_rename_refreshes_the_grant_map_at_once(self):
		# rename_doc ends with frappe.clear_cache(), which also drops the grant map.
		tar = self.grant_all()
		with self.set_user(REQUESTER):
			self.assertEqual(get_granting_tar(frappe.get_doc("Brand", self.brand)), tar.name)

		new_name = frappe.rename_doc("Brand", self.brand, "_Test TAR Brand Renamed", force=True)
		with self.set_user(REQUESTER):
			getdoc("Brand", new_name)  # the share followed the rename
			self.assertEqual(get_granting_tar(frappe.get_doc("Brand", new_name)), tar.name)

	def test_share_changed_outside_the_sync_is_picked_up_after_the_cache_ttl(self):
		import time

		from one_fm.one_fm.doctype.temporary_access_request import access

		tar = self.grant_all()
		with self.set_user(REQUESTER):
			self.assertEqual(get_granting_tar(frappe.get_doc("Brand", self.brand)), tar.name)

		# A patch or script moves the share with a direct write: no sync, no cache clear.
		share = frappe.db.get_value("DocShare", {"user": REQUESTER, "share_name": self.brand})
		frappe.db.set_value("DocShare", share, "share_name", self.other_brand, update_modified=False)
		moved = frappe.get_doc("Brand", self.other_brand)

		with self.set_user(REQUESTER):
			self.assertIsNone(get_granting_tar(moved), "cached map is still the old one")
			later = time.time() + 5 * 60 + 1
			with patch.object(access.time, "time", return_value=later):
				self.assertEqual(get_granting_tar(moved), tar.name)
				self.assertRaises(frappe.PermissionError, moved.run_method, "before_print", None)

	def test_hooks_read_redis_once_per_request_and_rebuild_once_per_ttl(self):
		import time

		from one_fm.one_fm.doctype.temporary_access_request import access

		self.grant_all()
		brand = frappe.get_doc("Brand", self.brand)
		clear_grant_cache()
		map_key = frappe.cache.make_key(access.CACHE_KEY)

		def map_reads(redis_get):
			return sum(1 for c in redis_get.call_args_list if c.args and c.args[0] == map_key)

		with (
			self.set_user(OTHER),
			patch.object(frappe.cache, "get", wraps=frappe.cache.get) as redis_get,
			patch.object(access, "_build_grant_map", wraps=access._build_grant_map) as build,
		):
			for _ in range(50):
				access.log_read_through_tar(brand)
				access.deny_print_through_tar(brand)
			self.assertEqual(map_reads(redis_get), 1)
			self.assertEqual(build.call_count, 1)

			with patch.object(access.time, "time", return_value=time.time() + 5 * 60 + 1):
				for _ in range(50):
					access.log_read_through_tar(brand)
					access.deny_print_through_tar(brand)
			self.assertEqual(map_reads(redis_get), 1, "stale map refreshed in place")
			self.assertEqual(build.call_count, 2, "one rebuild after the TTL, not one per call")

	def new_request_as_requester(self, **fields):
		import frappe.client

		doc = {
			"doctype": "Temporary Access Request",
			"employee": self.requester_employee,
			"valid_till": add_days(today(), 10),
			"reason": "Test",
			"temporary_access_request_item": [{"document_type": "Brand", "document_name": self.brand}],
			**fields,
		}
		with self.set_user(REQUESTER):
			return frappe.client.insert(doc)["name"]

	def test_requester_cannot_approve_their_own_request(self):
		import frappe.client

		name = self.new_request_as_requester(status="Approved")
		self.assertEqual(frappe.db.get_value("Temporary Access Request", name, "status"), "Pending")

		with self.set_user(REQUESTER):
			frappe.client.submit(frappe.get_doc("Temporary Access Request", name).as_dict())
			frappe.client.set_value("Temporary Access Request", name, "status", "Approved")
		self.assertEqual(frappe.db.get_value("Temporary Access Request", name, ["docstatus", "status"]), (1, "Pending"))

		sync_temporary_access()
		self.assert_reads(REQUESTER, "Brand", self.brand, False)

		# The map's write still works, and a later save keeps it.
		frappe.db.set_value("Temporary Access Request", name, "status", "Approved", update_modified=False)
		frappe.get_doc("Temporary Access Request", name).save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Temporary Access Request", name, "status"), "Approved")

	def test_requester_cannot_choose_the_approver(self):
		import frappe.client

		name = self.new_request_as_requester(approver=REQUESTER)
		self.assertEqual(frappe.db.get_value("Temporary Access Request", name, "approver"), APPROVER)
		with self.set_user(REQUESTER):
			frappe.client.set_value("Temporary Access Request", name, "approver", REQUESTER)
		self.assertEqual(frappe.db.get_value("Temporary Access Request", name, "approver"), APPROVER)

	def test_valid_till_limit_is_enforced_on_the_server(self):
		import frappe.client

		self.assertRaises(frappe.ValidationError, self.new_request_as_requester, valid_till=add_days(today(), 31))
		self.assertRaises(frappe.ValidationError, self.new_request_as_requester, valid_till=add_days(today(), -1))
		name = self.new_request_as_requester(valid_till=add_days(today(), 30))
		with self.set_user(REQUESTER):
			self.assertRaises(
				frappe.ValidationError,
				frappe.client.set_value,
				"Temporary Access Request",
				name,
				"valid_till",
				"2099-12-31",
			)

		# A draft whose date has since passed can still be saved unchanged, as the map does.
		frappe.db.set_value("Temporary Access Request", name, "valid_till", add_days(today(), -1))
		frappe.get_doc("Temporary Access Request", name).save(ignore_permissions=True)

	def test_request_is_locked_while_pending_approval(self):
		import frappe.client

		name = self.new_request_as_requester()
		# The map moves Draft to Pending Approval with a save; that save must pass.
		doc = frappe.get_doc("Temporary Access Request", name)
		doc.workflow_state = "Pending Approval"
		doc.save(ignore_permissions=True)

		with self.set_user(REQUESTER):
			self.assertRaises(
				frappe.ValidationError,
				frappe.client.set_value,
				"Temporary Access Request",
				name,
				"valid_till",
				add_days(today(), 20),
			)
			doc = frappe.get_doc("Temporary Access Request", name)
			doc.append("temporary_access_request_item", {"document_type": "Brand", "document_name": self.other_brand})
			self.assertRaises(frappe.ValidationError, doc.save)

		with self.set_user(APPROVER):
			frappe.client.set_value("Temporary Access Request", name, "rejection_note", "Not needed")

		# After a rejection the requester can revise again.
		frappe.db.set_value("Temporary Access Request", name, "workflow_state", "Request Rejected")
		with self.set_user(REQUESTER):
			frappe.client.set_value("Temporary Access Request", name, "valid_till", add_days(today(), 20))

	def test_listed_document_can_still_be_deleted(self):
		make_tar(self.requester_employee, [("Brand", self.other_brand)], submit=False)
		frappe.delete_doc("Brand", self.other_brand)
		self.assertFalse(frappe.db.exists("Brand", self.other_brand))
