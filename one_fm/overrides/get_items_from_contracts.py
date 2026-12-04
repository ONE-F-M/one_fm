import frappe
from frappe import _

RULES = "Generate Due Contract Invoices"


@frappe.whitelist()
def get_active_contracts_for_customer(customer: str):
    """Return active contracts for a customer."""
    frappe.has_permission("Contracts", "read", throw=True)
    contracts = frappe.get_list("Contracts", filters={
        "client": customer,
        "workflow_state": "Active"
    }, fields=["name", "project", "currency_"])
    return contracts


@frappe.whitelist()
def get_contract_invoice_items(contract: str, month: str, year: str | int, attendance_based_on: str = "Attendance Status"):
    """
    Core function for 'Get Items From -> Contracts' in Sales Invoice.
    The rule lives in the Server Script "Generate Due Contract Invoices" of the Contract Service
    Billing Scheduler process; this method only triggers it.
    Returns:
       { "items": [...], "project": "...", "site": "...", "currency": "..." }
    """
    frappe.has_permission("Contracts", "read", doc=contract, throw=True)

    from one_fm.one_fm.processa_rules import site_rules

    rules = site_rules(RULES)
    if rules is None:
        frappe.throw(_(
            "The Server Script {0} is missing, so the contract items cannot be fetched. "
            "Import the Contract Service Billing Scheduler process configuration and try again."
        ).format(RULES))

    return rules["get_contract_invoice_items"](contract, month, year, attendance_based_on)
