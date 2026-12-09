import frappe
from frappe.query_builder import DocType

from one_fm.grd.processa import retire_workflow


def execute():
	"""The Bank Account Lifecycle map drives the states and assigns every task."""
	retire_workflow("Bank Account", "Bank Account", ["Action Draft - HR User"])

	# Nothing closed the Payroll Officer ToDos once an account was opened.
	ToDo = DocType("ToDo")
	BankAccount = DocType("Bank Account")
	settled = (
		frappe.qb.from_(BankAccount)
		.select(BankAccount.name)
		.where(BankAccount.workflow_state.isin(["Active Account", "Inactive Account"]))
	)
	(
		frappe.qb.update(ToDo)
		.set(ToDo.status, "Cancelled")
		.where(ToDo.reference_type == "Bank Account")
		.where(ToDo.status == "Open")
		.where(ToDo.reference_name.isin(settled))
	).run()
