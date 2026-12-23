import frappe
from frappe.utils import flt
from frappe import _
from hrms.hr.doctype.leave_allocation.leave_allocation import LeaveAllocation

class LeaveAllocationOverride(LeaveAllocation):
    def validate(self):
        super().validate()
        self.validate_employee_gender_for_maternity()
        self.validate_hajj_leave()

    def validate_employee_gender_for_maternity(self):
        employees_gender  = frappe.db.get_value("Employee", self.employee, "gender")
        maternity_check  = frappe.db.get_value("Gender", employees_gender, "custom_maternity_required")
        maternity_leave_check  = frappe.db.get_value("Leave Type", self.leave_type, "custom_is_maternity")
        if not maternity_check and maternity_leave_check:
            frappe.throw("Maternity leave allocation is only allowed for eligible gender.")

    def validate_hajj_leave(self):
        employee_info = frappe.db.get_value("Employee", self.employee, ["one_fm_religion", "went_to_hajj"], as_dict=True)
        religion = employee_info.get("one_fm_religion")
        religion_check  = frappe.db.get_value("Religion", religion, "eligible_for_hajj")
        hajj_leave_check  = frappe.db.get_value("Leave Type", self.leave_type, "one_fm_is_hajj_leave")
        went_to_hajj = employee_info.get("went_to_hajj")
        if (not religion_check and hajj_leave_check) or (religion_check and went_to_hajj and hajj_leave_check):
            frappe.throw("Hajj leave allocation is only allowed for muslim staff who have not performed hajj before.")

    def validate_against_leave_applications(self):
        pass




# POST only: this writes the allocation and its ledger. Frappe only rolls a failed request back
# for POST/PUT/DELETE/PATCH (frappe.auth.UNSAFE_HTTP_METHODS), and the ledger writer can throw
# after the allocation fields have been written, so on GET a refusal would leave them committed
# with the ledger unwritten. The form button already posts via frappe.xcall.
@frappe.whitelist(methods=["POST"])
def update_annual_leave_allocation(name, new_leaves_allocated=None, from_date=None, leave_policy_assignment=None, employee=None):
    """
    Recompute the Annual Leave earned so far for one allocation and update, in the same call,
    new_leaves_allocated, total_leaves_allocated and the Leave Ledger (the balance is read from the ledger).

    Only `name` is used: the other arguments are still sent by the form button but are not trusted,
    the values are read from the stored allocation.
    """
    if not frappe.has_permission("Leave Allocation", "write", name):
        frappe.throw(_("You do not have permission to recompute this Leave Allocation."), frappe.PermissionError)

    allocation = frappe.get_doc("Leave Allocation", name)
    if allocation.docstatus != 1:
        frappe.throw(_("Only a submitted Leave Allocation can be recomputed."))

    employee = frappe.db.get_values("Employee", allocation.employee, ["status", "employee_name"], as_dict=1)
    if employee[0].status == "Left":
        frappe.throw(_(f"Employee: {employee[0].employee_name} has already left the company."))

    # Same formula and same daily rate as the nightly accrual. Reading the rate from the leave policy
    # here and from the company in the scheduler made the two disagree, so the button set one number
    # and the job overwrote it with another the same night.
    from one_fm.utils import get_earned_annual_leave

    calculated_leave_allocation = get_earned_annual_leave(allocation)
    if calculated_leave_allocation is None:
        frappe.throw(_("This Leave Allocation does not earn Annual Leave daily, there is nothing to recompute."))

    calculated_total = flt(calculated_leave_allocation) + flt(allocation.unused_leaves)

    current_new = flt(allocation.new_leaves_allocated)
    ledger_total = flt(frappe.db.get_value("Leave Ledger Entry", {
        "transaction_type": "Leave Allocation",
        "transaction_name": allocation.name,
        "docstatus": 1,
        "is_expired": 0,
    }, "sum(leaves)"))

    if (
        current_new == flt(calculated_leave_allocation)
        and flt(allocation.total_leaves_allocated) == calculated_total
        and ledger_total == calculated_total
    ):
        show_notification("No changes made", "Leave allocation is up to date", "blue")
        return

    # Document and ledger are changed together; the request commits them as one unit
    allocation.new_leaves_allocated = calculated_leave_allocation
    allocation.total_leaves_allocated = calculated_total
    frappe.db.set_value("Leave Allocation", allocation.name, {
        "new_leaves_allocated": calculated_leave_allocation,
        "total_leaves_allocated": calculated_total,
    })

    from one_fm.utils import update_leave_ledger_for_paid_annual_leave
    update_leave_ledger_for_paid_annual_leave(allocation)

    if current_new > flt(calculated_leave_allocation):
        show_notification("Unearned leaves found", "Unearned leaves cleared", "green")
    else:
        show_notification("Missing leave allocation found", "New leaves allocated", "green")


def show_notification(title, msg, indicator):
    frappe.msgprint(
        title=_(title),
        msg=_(msg),
        indicator=indicator
    )
