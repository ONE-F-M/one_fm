# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""WI-006051: Employee field clean-up, one removed field at a time.

Each removed field gets the same four checks: it is no longer defined (so the patches that
re-run the whole Employee set cannot bring it back), nothing is placed after it, the field
order no longer names it, and no other DocType still fetches from it.
"""

import json
import os

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.custom.custom_field.employee import get_employee_custom_fields
from one_fm.custom.property_setter.employee import get_employee_properties

# Every Employee field this work item has removed so far.
REMOVED_FIELDS = (
	"one_fm_duration_of_work_permit",
	"workflow_state",
	"bank_account",
	"signature",
	"custom_employee_photo",
	"custom_employee_image",
	"annual_leave_balance",
	"employee_signature",
)


class TestRemovedEmployeeFields(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.fields = {f["fieldname"]: f for f in get_employee_custom_fields()["Employee"]}

	def test_removed_fields_are_not_defined(self):
		for fieldname in REMOVED_FIELDS:
			self.assertNotIn(fieldname, self.fields)

	def test_nothing_is_placed_after_a_removed_field(self):
		# Frappe moves a field whose insert_after is missing to the end of the form, silently.
		for fieldname, field in self.fields.items():
			self.assertNotIn(field.get("insert_after"), REMOVED_FIELDS, msg=fieldname)

	def test_no_image_field_displays_a_removed_field(self):
		for fieldname, field in self.fields.items():
			if field.get("fieldtype") == "Image":
				self.assertNotIn(field.get("options"), REMOVED_FIELDS, msg=fieldname)

	def test_field_order_does_not_list_removed_fields(self):
		order = [p for p in get_employee_properties() if p.get("property") == "field_order"]
		self.assertTrue(order, "Employee has no field_order property setter any more")
		for setter in order:
			for fieldname in REMOVED_FIELDS:
				self.assertNotIn(f'"{fieldname}"', setter["value"], msg=fieldname)

	def test_no_doctype_in_the_app_fetches_a_removed_field(self):
		app_path = frappe.get_app_path("one_fm")
		fetches = {f"employee.{fieldname}" for fieldname in REMOVED_FIELDS}
		for root, _dirs, files in os.walk(app_path):
			if os.sep + "doctype" + os.sep not in root + os.sep:
				continue
			for name in files:
				if not name.endswith(".json"):
					continue
				with open(os.path.join(root, name)) as f:
					try:
						doc = json.load(f)
					except ValueError:
						continue
				if not isinstance(doc, dict) or doc.get("doctype") != "DocType":
					continue
				for df in doc.get("fields", []):
					self.assertNotIn(df.get("fetch_from"), fetches, msg=f"{doc['name']}.{df.get('fieldname')}")


class TestDurationOfWorkPermitPatch(FrappeTestCase):
	def test_patch_deletes_the_custom_field_and_keeps_the_column(self):
		from one_fm.patches.v15_0.remove_employee_duration_of_work_permit import CUSTOM_FIELD, execute

		if not frappe.db.exists("Custom Field", CUSTOM_FIELD):
			frappe.get_doc(
				{
					"doctype": "Custom Field",
					"dt": "Employee",
					"fieldname": "one_fm_duration_of_work_permit",
					"fieldtype": "Float",
					"label": "Duration of Work Permit (in Years)",
				}
			).insert(ignore_permissions=True)

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", CUSTOM_FIELD))
		self.assertIsNone(frappe.get_meta("Employee").get_field("one_fm_duration_of_work_permit"))
		# The stored values stay: on_trash does not drop the column.
		self.assertTrue(frappe.db.has_column("Employee", "one_fm_duration_of_work_permit"))

	def test_patch_runs_twice_without_error(self):
		from one_fm.patches.v15_0.remove_employee_duration_of_work_permit import execute

		execute()
		execute()


class TestWorkflowStatePatch(FrappeTestCase):
	def setUp(self):
		from one_fm.patches.v15_0.remove_employee_workflow_state import CUSTOM_FIELD

		self.custom_field = CUSTOM_FIELD
		if not frappe.db.exists("Custom Field", CUSTOM_FIELD):
			frappe.get_doc(
				{
					"doctype": "Custom Field",
					"dt": "Employee",
					"fieldname": "workflow_state",
					"fieldtype": "Link",
					"options": "Workflow State",
					"label": "Workflow State",
					"hidden": 1,
				}
			).insert(ignore_permissions=True)

	def test_patch_deletes_the_custom_field_and_keeps_the_column(self):
		from one_fm.patches.v15_0.remove_employee_workflow_state import execute

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", self.custom_field))
		self.assertIsNone(frappe.get_meta("Employee").get_field("workflow_state"))
		self.assertTrue(frappe.db.has_column("Employee", "workflow_state"))

	def test_patch_leaves_the_field_when_employee_has_a_workflow(self):
		from unittest.mock import patch

		from one_fm.patches.v15_0 import remove_employee_workflow_state as module

		real_exists = frappe.db.exists

		def exists(doctype, *args, **kwargs):
			if doctype == "Workflow":
				return "Employee Workflow"
			return real_exists(doctype, *args, **kwargs)

		with patch.object(module.frappe.db, "exists", side_effect=exists):
			module.execute()

		self.assertTrue(frappe.db.exists("Custom Field", self.custom_field))

	def test_patch_runs_twice_without_error(self):
		from one_fm.patches.v15_0.remove_employee_workflow_state import execute

		execute()
		execute()


class TestBankAccountRemoval(FrappeTestCase):
	def test_no_bank_account_hook_writes_the_employee(self):
		# Read the module, not frappe.get_hooks: the hooks cache is shared with the site.
		from one_fm import hooks

		methods = hooks.doc_events.get("Bank Account", {}).get("after_insert", [])
		if isinstance(methods, str):
			methods = [methods]
		for method in methods:
			self.assertNotIn("doc_methods.bank_account", method)

	def test_column_break_keeps_its_place(self):
		fields = {f["fieldname"]: f for f in get_employee_custom_fields()["Employee"]}
		self.assertEqual(fields["column_break_120"]["insert_after"], "job_offer_salary_structure")

	def test_patch_moves_the_column_break_and_deletes_the_field(self):
		from one_fm.patches.v15_0.remove_employee_bank_account import (
			COLUMN_BREAK,
			CUSTOM_FIELD,
			NEW_ANCHOR,
			execute,
		)

		if not frappe.db.exists("Custom Field", CUSTOM_FIELD):
			frappe.get_doc(
				{
					"doctype": "Custom Field",
					"dt": "Employee",
					"fieldname": "bank_account",
					"fieldtype": "Link",
					"options": "Bank Account",
					"label": "Bank Account",
					"insert_after": NEW_ANCHOR,
				}
			).insert(ignore_permissions=True)
		if frappe.db.exists("Custom Field", COLUMN_BREAK):
			frappe.db.set_value("Custom Field", COLUMN_BREAK, "insert_after", "bank_account")

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", CUSTOM_FIELD))
		self.assertIsNone(frappe.get_meta("Employee").get_field("bank_account"))
		self.assertTrue(frappe.db.has_column("Employee", "bank_account"))
		if frappe.db.exists("Custom Field", COLUMN_BREAK):
			self.assertEqual(frappe.db.get_value("Custom Field", COLUMN_BREAK, "insert_after"), NEW_ANCHOR)

	def test_patch_runs_twice_without_error(self):
		from one_fm.patches.v15_0.remove_employee_bank_account import execute

		execute()
		execute()


class TestSignatureRemoval(FrappeTestCase):
	def test_get_signatures_is_gone(self):
		from one_fm.one_fm.doctype.purchase_request.purchase_request import PurchaseRequest
		from one_fm.one_fm.doctype.supplier_purchase_order.supplier_purchase_order import (
			SupplierPurchaseOrder,
		)

		self.assertFalse(hasattr(PurchaseRequest, "get_signatures"))
		self.assertFalse(hasattr(SupplierPurchaseOrder, "get_signatures"))

	def test_no_print_format_in_the_app_calls_get_signatures(self):
		# A call to a missing method makes Frappe's Jinja raise, which breaks the print.
		app_path = frappe.get_app_path("one_fm")
		for root, _dirs, files in os.walk(app_path):
			for name in files:
				if name.endswith(".json") and ("print_format" in root or name == "print_format.json"):
					with open(os.path.join(root, name)) as f:
						self.assertNotIn("get_signatures", f.read(), msg=os.path.join(root, name))

	def test_strip_removes_the_production_block_and_nothing_else(self):
		from one_fm.patches.v15_0.remove_employee_signature import strip_signature_block

		# The block exactly as it is in "Supplier Purchase Order PF" on production.
		html = (
			"<p>SUPPLIER SIGNATURE AND STAMP</p><br>\n"
			'                {%if doc.get_signatures(doc.requested_by)%}<img src="{{doc.get_signatures(doc.requested_by)}}" style="max-height:80px" />{%endif%}\n'
			"            </td>"
		)
		self.assertEqual(
			strip_signature_block(html), "<p>SUPPLIER SIGNATURE AND STAMP</p><br>\n            </td>"
		)
		self.assertEqual(strip_signature_block("<p>{% if doc.x %}y{% endif %}</p>"), "<p>{% if doc.x %}y{% endif %}</p>")

	def test_patch_strips_the_call_from_a_stored_print_format(self):
		from one_fm.patches.v15_0.remove_employee_signature import execute

		name = "_Test WI-006051 Signature PF"
		frappe.get_doc(
			{
				"doctype": "Print Format",
				"name": name,
				"doc_type": "Supplier Purchase Order",
				"custom_format": 1,
				"print_format_type": "Jinja",
				"html": '<td>{%if doc.get_signatures(doc.requested_by)%}<img src="{{doc.get_signatures(doc.requested_by)}}" />{%endif%}</td>',
			}
		).insert(ignore_permissions=True)

		execute()

		self.assertEqual(frappe.db.get_value("Print Format", name, "html"), "<td></td>")

	def test_patch_deletes_the_custom_field_and_keeps_the_column(self):
		from one_fm.patches.v15_0.remove_employee_signature import CUSTOM_FIELD, execute

		if not frappe.db.exists("Custom Field", CUSTOM_FIELD):
			frappe.get_doc(
				{
					"doctype": "Custom Field",
					"dt": "Employee",
					"fieldname": "signature",
					"fieldtype": "Attach Image",
					"label": "Signature",
					"hidden": 1,
				}
			).insert(ignore_permissions=True)

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", CUSTOM_FIELD))
		self.assertIsNone(frappe.get_meta("Employee").get_field("signature"))
		self.assertTrue(frappe.db.has_column("Employee", "signature"))

	def test_patch_runs_twice_without_error(self):
		from one_fm.patches.v15_0.remove_employee_signature import execute

		execute()
		execute()


class TestEmployeePhotoRemoval(FrappeTestCase):
	def test_employee_form_script_no_longer_touches_the_photo(self):
		path = os.path.join(frappe.get_app_path("one_fm"), "public", "js", "doctype_js", "employee.js")
		with open(path) as f:
			source = f.read()
		self.assertNotIn("custom_employee_photo", source)
		self.assertNotIn("set_grd_fields", source)

	def test_employee_id_takes_its_photo_from_the_standard_image_field(self):
		# The removed field was never Employee ID's source; this pins that it still is not.
		field = frappe.get_meta("Employee ID").get_field("employee_image_link")
		self.assertEqual(field.fetch_from, "employee.image")

	def test_patch_deletes_the_custom_field_and_keeps_the_column(self):
		from one_fm.patches.v15_0.remove_employee_photo import CUSTOM_FIELD, execute

		if not frappe.db.exists("Custom Field", CUSTOM_FIELD):
			frappe.get_doc(
				{
					"doctype": "Custom Field",
					"dt": "Employee",
					"fieldname": "custom_employee_photo",
					"fieldtype": "Attach Image",
					"label": "Employee Photo",
				}
			).insert(ignore_permissions=True)

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", CUSTOM_FIELD))
		self.assertIsNone(frappe.get_meta("Employee").get_field("custom_employee_photo"))
		self.assertTrue(frappe.db.has_column("Employee", "custom_employee_photo"))

	def test_patch_runs_twice_without_error(self):
		from one_fm.patches.v15_0.remove_employee_photo import execute

		execute()
		execute()


class TestEmployeeImageRemoval(FrappeTestCase):
	def test_work_permit_salary_keeps_its_place(self):
		fields = {f["fieldname"]: f for f in get_employee_custom_fields()["Employee"]}
		self.assertEqual(fields["work_permit_salary"]["insert_after"], "work_permit")

	def test_employee_id_photo_does_not_come_from_the_removed_field(self):
		meta = frappe.get_meta("Employee ID")
		self.assertEqual(meta.get_field("employee_image_link").fetch_from, "employee.image")
		# Employee ID's own "employee_image" shows employee_image_link, not Employee's field.
		self.assertEqual(meta.get_field("employee_image").options, "employee_image_link")

	def test_patch_moves_work_permit_salary_and_deletes_the_field(self):
		from one_fm.patches.v15_0.remove_employee_image import CUSTOM_FIELD, FOLLOWER, NEW_ANCHOR, execute

		if not frappe.db.exists("Custom Field", CUSTOM_FIELD):
			frappe.get_doc(
				{
					"doctype": "Custom Field",
					"dt": "Employee",
					"fieldname": "custom_employee_image",
					"fieldtype": "Image",
					"label": "Employee Image",
					"insert_after": NEW_ANCHOR,
				}
			).insert(ignore_permissions=True)
		if frappe.db.exists("Custom Field", FOLLOWER):
			frappe.db.set_value("Custom Field", FOLLOWER, "insert_after", "custom_employee_image")

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", CUSTOM_FIELD))
		self.assertIsNone(frappe.get_meta("Employee").get_field("custom_employee_image"))
		if frappe.db.exists("Custom Field", FOLLOWER):
			self.assertEqual(frappe.db.get_value("Custom Field", FOLLOWER, "insert_after"), NEW_ANCHOR)

	def test_patch_runs_twice_without_error(self):
		from one_fm.patches.v15_0.remove_employee_image import execute

		execute()
		execute()


class TestAnnualLeaveBalanceRemoval(FrappeTestCase):
	def test_went_to_hajj_keeps_its_place(self):
		fields = {f["fieldname"]: f for f in get_employee_custom_fields()["Employee"]}
		self.assertEqual(fields["went_to_hajj"]["insert_after"], "attendance_device_id")

	def test_absence_case_keeps_its_own_field(self):
		self.assertIsNotNone(frappe.get_meta("Absence Case").get_field("annual_leave_balance"))

	def test_patch_drops_only_the_employee_column_from_a_saved_report(self):
		import json

		from one_fm.patches.v15_0.remove_employee_annual_leave_balance import drop_report_columns

		name = "_Test WI-006051 Leave Report"
		columns = [
			{"fieldname": "employee", "fieldtype": "Link", "options": "Employee"},
			{"fieldname": "annual_leave", "fieldtype": "Float"},
			# The extra Employee column, as it is in "Saoud version leave report." on production.
			{
				"fieldname": "annual_leave_balance",
				"fieldtype": "Float",
				"link_field": "employee",
				"doctype": "Employee",
			},
			# Another doctype's field with the same name stays.
			{"fieldname": "annual_leave_balance", "doctype": "Absence Case"},
		]
		frappe.get_doc(
			{
				"doctype": "Report",
				"report_name": name,
				"ref_doctype": "Employee",
				"report_type": "Report Builder",
				"is_standard": "No",
				"json": json.dumps({"columns": columns}),
			}
		).insert(ignore_permissions=True)

		drop_report_columns()

		kept = json.loads(frappe.db.get_value("Report", name, "json"))["columns"]
		self.assertEqual(
			[(c["fieldname"], c.get("doctype")) for c in kept],
			[("employee", None), ("annual_leave", None), ("annual_leave_balance", "Absence Case")],
		)

	def test_patch_moves_went_to_hajj_and_deletes_the_field(self):
		from one_fm.patches.v15_0.remove_employee_annual_leave_balance import (
			CUSTOM_FIELD,
			FOLLOWER,
			NEW_ANCHOR,
			execute,
		)

		if not frappe.db.exists("Custom Field", CUSTOM_FIELD):
			frappe.get_doc(
				{
					"doctype": "Custom Field",
					"dt": "Employee",
					"fieldname": "annual_leave_balance",
					"fieldtype": "Float",
					"label": "Annual Leave Balance",
					"insert_after": NEW_ANCHOR,
				}
			).insert(ignore_permissions=True)
		if frappe.db.exists("Custom Field", FOLLOWER):
			frappe.db.set_value("Custom Field", FOLLOWER, "insert_after", "annual_leave_balance")

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", CUSTOM_FIELD))
		self.assertIsNone(frappe.get_meta("Employee").get_field("annual_leave_balance"))
		self.assertTrue(frappe.db.has_column("Employee", "annual_leave_balance"))
		if frappe.db.exists("Custom Field", FOLLOWER):
			self.assertEqual(frappe.db.get_value("Custom Field", FOLLOWER, "insert_after"), NEW_ANCHOR)

	def test_patch_runs_twice_without_error(self):
		from one_fm.patches.v15_0.remove_employee_annual_leave_balance import execute

		execute()
		execute()


class TestEmployeeSignatureRemoval(FrappeTestCase):
	def test_children_details_section_keeps_its_place(self):
		fields = {f["fieldname"]: f for f in get_employee_custom_fields()["Employee"]}
		self.assertEqual(fields["children_details_section"]["insert_after"], "health_details")

	def test_fetch_employee_signature_is_gone(self):
		# It was whitelisted with no permission check: any user could read any signature.
		import one_fm.utils

		self.assertFalse(hasattr(one_fm.utils, "fetch_employee_signature"))

	def test_declaration_no_longer_writes_the_employee(self):
		from unittest.mock import patch

		from one_fm.hiring.doctype.electronic_signature_declaration.electronic_signature_declaration import (
			ElectronicSignatureDeclaration,
		)

		self.assertFalse(hasattr(ElectronicSignatureDeclaration, "update_employee_doc"))

		doc = frappe.new_doc("Electronic Signature Declaration")
		doc.new_employee = 0
		doc.employee = "HR-EMP-00001"
		doc.applicant_signature = "data:image/png;base64,AAAA"
		with patch.object(frappe, "get_doc", side_effect=AssertionError("loaded a document")), patch.object(
			ElectronicSignatureDeclaration, "update_onboarding_doc"
		) as onboarding:
			doc.on_update_after_submit()
		onboarding.assert_not_called()

	def test_declaration_for_a_new_employee_still_updates_the_onboarding(self):
		from unittest.mock import patch

		from one_fm.hiring.doctype.electronic_signature_declaration.electronic_signature_declaration import (
			ElectronicSignatureDeclaration,
		)

		doc = frappe.new_doc("Electronic Signature Declaration")
		doc.new_employee = 1
		with patch.object(ElectronicSignatureDeclaration, "update_onboarding_doc") as onboarding:
			doc.on_update_after_submit()
		onboarding.assert_called_once_with()

	def test_patch_moves_the_section_and_deletes_the_field(self):
		from one_fm.patches.v15_0.remove_employee_signature_field import (
			CUSTOM_FIELD,
			FOLLOWER,
			NEW_ANCHOR,
			execute,
		)

		if not frappe.db.exists("Custom Field", CUSTOM_FIELD):
			frappe.get_doc(
				{
					"doctype": "Custom Field",
					"dt": "Employee",
					"fieldname": "employee_signature",
					"fieldtype": "Signature",
					"label": "Employee Signature",
					"insert_after": NEW_ANCHOR,
				}
			).insert(ignore_permissions=True)
		if frappe.db.exists("Custom Field", FOLLOWER):
			frappe.db.set_value("Custom Field", FOLLOWER, "insert_after", "employee_signature")

		execute()

		self.assertFalse(frappe.db.exists("Custom Field", CUSTOM_FIELD))
		self.assertIsNone(frappe.get_meta("Employee").get_field("employee_signature"))
		self.assertTrue(frappe.db.has_column("Employee", "employee_signature"))
		if frappe.db.exists("Custom Field", FOLLOWER):
			self.assertEqual(frappe.db.get_value("Custom Field", FOLLOWER, "insert_after"), NEW_ANCHOR)

	def test_patch_runs_twice_without_error(self):
		from one_fm.patches.v15_0.remove_employee_signature_field import execute

		execute()
		execute()
