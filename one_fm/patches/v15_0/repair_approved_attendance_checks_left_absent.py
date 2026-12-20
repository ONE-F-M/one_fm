import frappe

ATTENDANCE_CHECKS = (
	"HR-AC-HR-EMP-00012_2026-10-12_Basic",
	"HR-AC-HR-EMP-00016_2026-10-18_Basic",
	"HR-AC-HR-EMP-04598_2026-11-02_Basic",
	"HR-AC-HR-EMP-04597_2026-11-02_Basic",
	"HR-AC-HR-EMP-04563_2026-11-04_Basic",
	"HR-AC-HR-EMP-04370_2026-11-10_Basic",
	"HR-AC-HR-EMP-00543_2026-11-10_Basic",
	"HR-AC-HR-EMP-04659_2026-11-12_Basic",
	"HR-AC-HR-EMP-02707_2026-11-21_Basic",
	"HR-AC-HR-EMP-03124_2026-11-28_Basic",
	"HR-AC-HR-EMP-00543_2026-11-30_Basic",
	"HR-AC-HR-EMP-00044_2026-12-04_Over-Time",
	"HR-AC-HR-EMP-02846_2026-12-04_Basic",
	"HR-AC-HR-EMP-00016_2026-12-10_Basic",
	"HR-AC-HR-EMP-02633_2026-12-11_Basic",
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
