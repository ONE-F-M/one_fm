import frappe

INDEXES = (
	("Employee Checkin", "shift_assignment"),
	("Employee Checkin", "date"),
	("Shift Assignment", "start_datetime"),
	("Shift Assignment", "end_datetime"),
)


def execute():
	for doctype, fieldname in INDEXES:
		frappe.db.add_index(doctype, [fieldname], f"{fieldname}_index")
