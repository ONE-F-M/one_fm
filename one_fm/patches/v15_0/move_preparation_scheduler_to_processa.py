import frappe

# WI-005345: the monthly Preparation batch is made by the Preparation Scheduler - v1 map's
# timer. The Process Task that ran this method (P-TASK-2025-00014) and its Scheduled Job
# Type are turned off. The Process Task stays for history.
METHOD = "one_fm.grd.doctype.preparation.preparation.create_preparation_record"


def execute():
	for name in frappe.get_all("Process Task", filters={"method": METHOD}, pluck="name"):
		frappe.db.set_value("Process Task", name, "is_active", 0)
	frappe.db.delete("Scheduled Job Type", {"method": METHOD})
