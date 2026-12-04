import frappe

from one_fm.grd.processa import retire_workflow

DOCTYPE = "Duty Commencement"


def execute():
	retire_workflow(DOCTYPE, DOCTYPE, ())
	# Inactive since 2021 and not in the repo.
	if frappe.db.exists("Workflow", "Duty Commencement 1"):
		frappe.delete_doc("Workflow", "Duty Commencement 1", ignore_permissions=True)
