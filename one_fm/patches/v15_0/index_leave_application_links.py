import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

from one_fm.custom.custom_field.shift_assignment import get_shift_assignment_custom_fields


def execute():
	"""Index the Attendance and Shift Assignment links to Leave Application; cancelling a leave looks them up."""
	create_custom_fields(get_shift_assignment_custom_fields(), update=True)
	make_property_setter(
		"Attendance", "leave_application", "search_index", "1", "Check", validate_fields_for_doctype=False
	)
	frappe.db.updatedb("Attendance")
