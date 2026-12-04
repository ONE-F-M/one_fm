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
	"""Start the Bank Account Lifecycle for every open Employee account with no live instance.

	Run once after the map is deployed: bench execute one_fm.api.doc_methods.bank_account.start_bank_account_instances
	Safe to rerun. Active, Inactive and rejected accounts are left out: their waiting task has a fixed
	assignee, so each would put a ToDo on that user for good.
	"""
	from processa.processa_engine.instances.starting import start_process

	started = 0
	accounts = frappe.get_all(
		"Bank Account",
		filters={
			"party_type": "Employee",
			"workflow_state": ["not in", ["Active Account", "Inactive Account", "Rejected by Accounts"]],
		},
		pluck="name",
	)
	for name in accounts:
		if frappe.db.exists(
			"BPMN Process Instance",
			{"context_doctype": "Bank Account", "context_docname": name, "status": ["!=", "Cancelled"]},
		):
			continue
		frappe.db.commit()  # processa commits when it halts an instance, so a savepoint does not survive  # nosemgrep
		try:
			start_process(BANK_ACCOUNT_PROCESS, "Bank Account", name)
			started += 1
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Bank Account backfill failed for {name}", message=frappe.get_traceback())

	frappe.db.commit()  # one-off bench execute, keeps the last batch  # nosemgrep
	return started
