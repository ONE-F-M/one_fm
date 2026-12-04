import frappe

def after_insert(doc, event):
    """
        Bank Account document event that update Employee document if
        Salary Mode='Bank'
    """
    if(doc.party_type=='Employee' and doc.party):
        employee = frappe.get_doc(doc.party_type, doc.party)
        if employee.salary_mode=='Bank' and not employee.bank_account:
            employee.db_set('bank_account', doc.name)
            employee.reload()


BANK_ACCOUNT_PROCESS = "Bank Account Lifecycle - v1"


def start_bank_account_instances():
	"""Start the Bank Account Lifecycle for every Employee account with no live instance.

	Run once after the map is deployed: bench execute one_fm.api.doc_methods.bank_account.start_bank_account_instances
	Safe to rerun. Active and Inactive accounts park on their waiting task; the rest take the Set Draft path.
	"""
	from processa.processa_engine.instances.starting import start_process

	started = 0
	accounts = frappe.get_all("Bank Account", filters={"party_type": "Employee"}, pluck="name")
	for count, name in enumerate(accounts, start=1):
		if frappe.db.exists(
			"BPMN Process Instance",
			{"context_doctype": "Bank Account", "context_docname": name, "status": ["!=", "Cancelled"]},
		):
			continue
		frappe.db.savepoint("bank_account_backfill")
		try:
			start_process(BANK_ACCOUNT_PROCESS, "Bank Account", name)
			started += 1
		except Exception:
			frappe.db.rollback(save_point="bank_account_backfill")
			frappe.log_error(title=f"Bank Account backfill failed for {name}", message=frappe.get_traceback())
		if count % 50 == 0:
			frappe.db.commit()  # one-off bench execute over ~2,950 accounts, batches of 50  # nosemgrep

	frappe.db.commit()  # one-off bench execute, keeps the last batch  # nosemgrep
	return started
