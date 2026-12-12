import frappe

from one_fm.grd.processa import retire_workflow

# The daily reminder now runs as a Processa timer process, so the Frappe-side job and task are retired.
REMINDER_METHOD = "one_fm.overrides.quality_feedback.send_quality_feedback_reminders"


def execute():
	retire_workflow("Quality Feedback", "Quality Feedback", ())

	frappe.db.set_value("Process Task", {"method": REMINDER_METHOD}, "is_active", 0)
	frappe.db.delete("Scheduled Job Type", {"method": REMINDER_METHOD})
