import frappe

from one_fm.custom.client_script.rl_payment_reconciliation import get_rl_payment_reconciliation_client_scripts


def execute():
	for script in get_rl_payment_reconciliation_client_scripts():
		if frappe.db.exists("Client Script", script["name"]):
			frappe.get_doc("Client Script", script["name"]).update(script).save()
		else:
			frappe.get_doc({"doctype": "Client Script", **script}).insert()
