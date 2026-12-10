"""Core functions one_fm replaces where Frappe has no hook. Applied by the before_request and before_job hooks."""
import frappe.core.doctype.user_permission.user_permission as user_permission
import frappe.workflow.doctype.workflow_action.workflow_action as workflow_action
from erpnext.accounts.doctype.payment_entry.payment_entry import PaymentEntry
from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals

from one_fm.operations.doctype.contracts.contracts import calculate_item_values
from one_fm.overrides.payment_entry import add_party_gl_entries_
from one_fm.overrides.purchase_order import calculate_margin
from one_fm.overrides.workflow import get_next_possible_transitions
from one_fm.permissions import get_custom_user_permissions


def apply():
	user_permission.get_user_permissions = get_custom_user_permissions
	workflow_action.get_next_possible_transitions = get_next_possible_transitions
	PaymentEntry.add_party_gl_entries = add_party_gl_entries_
	calculate_taxes_and_totals.calculate_item_values = calculate_item_values
	calculate_taxes_and_totals.calculate_margin = calculate_margin
