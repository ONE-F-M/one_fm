import frappe

# Only the checks named in HD Ticket 1989383; the raiser confirmed the employee was on duty on these dates
ATTENDANCE_CHECKS = (
	"HR-AC-HR-EMP-02573_2026-11-27_Basic",
	"HR-AC-HR-EMP-02573_2026-11-29_Basic",
	"HR-AC-HR-EMP-02573_2026-12-13_Basic",
	"HR-AC-HR-EMP-02573_2026-12-15_Basic",
)


def execute():
	"""Re-run the punch and Attendance steps of approval for checks approved Present whose Attendance stayed Absent."""
	for name in ATTENDANCE_CHECKS:
		try:
			if _repair_attendance_check(name):
				frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Repair Attendance Check {name}", message=frappe.get_traceback())


def _repair_attendance_check(name):
	if not frappe.db.exists("Attendance Check", name):
		return False

	doc = frappe.get_doc("Attendance Check", name)
	if doc.docstatus != 1 or doc.attendance_status != "Present":
		return False

	attendance = frappe.db.get_value("Attendance", doc.attendance, ["docstatus", "status"], as_dict=True) if doc.attendance else None
	if not attendance or attendance.docstatus != 1 or attendance.status != "Absent":
		return False

	doc.update_employee_checkin_records()
	doc.mark_attendance()
	return True
