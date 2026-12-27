"""WI-006051: remove "Annual Leave Balance" from Employee.

No code reads or updates this field, so the values it holds are old. The real balance comes
from the leave ledger. Absence Case has its own annual_leave_balance field, which stays.

Three steps:

1. went_to_hajj was placed after this field; it moves to attendance_device_id, the field this
   one sat after, so the form keeps its layout.
2. Saved reports that added this field as an extra Employee column (on production, the
   Custom Report "Saoud version leave report.") lose that column. Frappe would otherwise
   drop the field from the query and show the column blank.
3. The Custom Field is deleted. delete_doc runs its on_trash, which also clears any Property
   Setter on it. The tabEmployee column is left in place.
"""

import json

import frappe

CUSTOM_FIELD = "Employee-annual_leave_balance"
FOLLOWER = "Employee-went_to_hajj"
NEW_ANCHOR = "attendance_device_id"
FIELDNAME = "annual_leave_balance"


def is_removed_column(column) -> bool:
	return (
		isinstance(column, dict)
		and column.get("fieldname") == FIELDNAME
		and column.get("doctype") == "Employee"
	)


def drop_report_columns():
	for report in frappe.get_all(
		"Report", filters={"json": ["like", f"%{FIELDNAME}%"]}, fields=["name", "json"]
	):
		try:
			data = json.loads(report.json)
		except (TypeError, ValueError):
			continue
		if not isinstance(data, dict) or not isinstance(data.get("columns"), list):
			continue

		columns = [c for c in data["columns"] if not is_removed_column(c)]
		if len(columns) != len(data["columns"]):
			data["columns"] = columns
			frappe.db.set_value("Report", report.name, "json", json.dumps(data), update_modified=False)


def execute():
	if frappe.db.get_value("Custom Field", FOLLOWER, "insert_after") == FIELDNAME:
		frappe.db.set_value("Custom Field", FOLLOWER, "insert_after", NEW_ANCHOR)

	drop_report_columns()

	if frappe.db.exists("Custom Field", CUSTOM_FIELD):
		frappe.delete_doc("Custom Field", CUSTOM_FIELD, ignore_permissions=True)

	frappe.clear_cache(doctype="Employee")
