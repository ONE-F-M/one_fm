from __future__ import unicode_literals

import frappe
from frappe.model.db_query import DatabaseQuery

@frappe.whitelist()
def get_data(rfm: str | None = None, rfp: str | None = None, por: str | None = None,
	start: int = 0, sort_by: str = '', sort_order: str = 'desc'):
	'''Return data to render the item dashboard'''
	frappe.has_permission('Purchase Order', 'read', throw=True)
	filters_rfm = []
	if rfm:
		filters_rfm.append(['name', '=', rfm])
	if rfp:
		filters_rfm.append(['name', '=', frappe.db.get_value('Request for Purchase', rfp, 'request_for_material')])
	try:
		# check if user has any restrictions based on user permissions on warehouse
		if DatabaseQuery('Warehouse', user=frappe.session.user).build_match_conditions():
			pass # filters.append(['warehouse', 'in', [w.name for w in frappe.get_list('Warehouse')]])
	except frappe.PermissionError:
		# user does not have access on warehouse
		return []

	filters_rfm.append(['docstatus', '<', 2])
	items = frappe.db.get_all('Request for Material', fields=['name'],
		filters=filters_rfm,
		limit_start=start,
		limit_page_length='21')

	for item in items:
		exists_rfp = frappe.db.exists('Request for Purchase', {'request_for_material': item.name})
		item.update({'rfp': ''})
		item.update({'qcs': ''})
		item.update({'po': ''})
		item.update({'po_workflow': ''})
		item.update({'pr': ''})
		item.update({'pi': ''})
		item.update({'pi_status': ''})
		item.update({'progress': 20})
		item.update({'progress_bgc': '00FF00;'})
		item.update({'rfm_status': frappe.db.get_value('Request for Material', item.name, 'docstatus')})
		item.update({'rfp_status': ''})
		item.update({'po_status': ''})
		item.update({'pr_status': ''})
		item.update({'qcs_status': ''})
		if exists_rfp:
			item.update({'rfp': exists_rfp})
			item.update({'progress': 40})
			item.update({'rfp_status': frappe.db.get_value('Request for Purchase', exists_rfp, 'docstatus')})
			exists_po = frappe.db.exists('Purchase Order', {'one_fm_request_for_purchase': exists_rfp})
			exists_qcs = frappe.db.exists('Quotation Comparison Sheet', {'request_for_purchase': exists_rfp})
			if exists_qcs:
				item.update({'qcs': exists_qcs})
				item.update({'qcs_status': frappe.db.get_value('Quotation Comparison Sheet', exists_qcs, 'docstatus')})
			if exists_po:
				item.update({'progress': 60})
				item.update({'po': exists_po})
				item.update({'po_status': frappe.db.get_value('Purchase Order', exists_po, 'docstatus')})
				item.update({'po_workflow': frappe.db.get_value('Purchase Order', exists_po, 'workflow_state')})
				# exists_pr = frappe.db.exists('Purchase Receipt', {'purchase_order': exists_po})
				Receipt = frappe.qb.DocType('Purchase Receipt')
				ReceiptItem = frappe.qb.DocType('Purchase Receipt Item')
				pr_list = (
					frappe.qb.from_(Receipt)
					.inner_join(ReceiptItem).on(ReceiptItem.parent == Receipt.name)
					.select(Receipt.name, Receipt.docstatus)
					.distinct()
					.where(ReceiptItem.purchase_order == exists_po)
				).run(as_dict=True)
				if pr_list:
					item.update({'progress': 80})
					i = 1
					for pr in pr_list:
						if i == 1:
							item.update({'pr': pr.name})
							item.update({'pr_status': pr.docstatus})
							Invoice = frappe.qb.DocType('Purchase Invoice')
							InvoiceItem = frappe.qb.DocType('Purchase Invoice Item')
							pi_list = (
								frappe.qb.from_(Invoice)
								.inner_join(InvoiceItem).on(InvoiceItem.parent == Invoice.name)
								.select(Invoice.name, Invoice.docstatus)
								.distinct()
								.where(InvoiceItem.purchase_receipt == pr.name)
							).run(as_dict=True)
							if pi_list:
								item.update({'progress': 100})
								item.update({'progress_bgc': 'blue;'})
								j = 1
								for pi in pi_list:
									if j == 1:
										item.update({'pi': pi.name})
										item.update({'pi_status': pi.docstatus})
									j += 1
						i += 1



	return items
