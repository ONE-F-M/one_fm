import frappe

from one_fm.grd.processa import retire_workflow

DOCTYPE = "Work Contract"


def execute():
	retire_workflow(DOCTYPE, DOCTYPE, ())
	if frappe.db.exists("Notification", "Work Contract"):
		frappe.db.set_value("Notification", "Work Contract", "enabled", 0)
