import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field

from one_fm.custom.custom_field.employee import get_employee_custom_fields


def execute():
	field = next(
		row for row in get_employee_custom_fields()["Employee"] if row["fieldname"] == "is_store_reviewer"
	)
	create_custom_field("Employee", field)

	singles = frappe.qb.Table("tabSingles")
	is_old_value = (singles.doctype == "Operation Settings") & (singles.field == "store_reviewer")
	rows = frappe.qb.from_(singles).select(singles.value).where(is_old_value).run()
	if not rows:
		return

	employee = rows[0][0]
	if employee and frappe.db.exists("Employee", employee):
		frappe.db.set_value("Employee", employee, "is_store_reviewer", 1)
	frappe.qb.from_(singles).delete().where(is_old_value).run()
