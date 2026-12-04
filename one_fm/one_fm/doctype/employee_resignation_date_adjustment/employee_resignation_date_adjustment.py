import frappe
from frappe.model.document import Document
from frappe import _

from one_fm.one_fm import processa_rules

CHECK_SUBMIT_SCRIPT = "Resignation Date Adjustment — Check Submit"


def date_rules():
    """The date rules of the process map's Check Submit script; the owner edits them there."""
    rules = processa_rules.site_rules(CHECK_SUBMIT_SCRIPT)
    if rules is None:
        frappe.throw(_("Server Script Resignation Date Adjustment — Check Submit is missing. Import the Employee Resignation Date Adjustment process configuration."))
    return rules


class EmployeeResignationDateAdjustment(Document):
    def validate(self):
        if self.is_new():
            self.validate_date_change_allowed()
        if self.workflow_state != "Approved":
            self.set_approver()
        self.validate_extended_relieving_date()
        self.validate_adjustment_direction()

    def validate_extended_relieving_date(self):
        # mandatory_depends_on on the field only enforces this in the browser --
        # it's never checked server-side, so a Draft can be saved without it,
        # but "Submit for Review" and beyond must not proceed without it.
        if self.workflow_state and self.workflow_state != "Draft" and not self.extended_relieving_date:
            frappe.throw(
                _("New Relieving Date is mandatory before submitting this request for review."),
                title=_("Missing New Relieving Date"),
            )

    def validate_date_change_allowed(self):
        if not date_rules()["date_change_allowed"](self.employee_resignation, frappe.get_roles()):
            frappe.throw(
                _("A date change can only be requested while the resignation is waiting for its first approval. Please ask HR to change the date."),
                frappe.PermissionError,
                title=_("Date Change Not Allowed"),
            )

    def validate_adjustment_direction(self):
        """An Extension must move the Relieving Date later, a Reduction earlier but not into the past."""
        if not (self.extended_relieving_date and self.employee_resignation) or self.workflow_state == "Approved":
            return

        # Checked while the request is drafted or submitted, and again if the date or type changes later.
        before = self.get_doc_before_save()
        if (
            before
            and before.get("workflow_state") not in (None, "", "Draft")
            and not (self.has_value_changed("extended_relieving_date") or self.has_value_changed("adjustment_type"))
        ):
            return

        current = frappe.db.get_value("Employee Resignation", self.employee_resignation, "relieving_date")
        errors = date_rules()["date_errors"](self.adjustment_type, self.extended_relieving_date, current)
        if errors:
            frappe.throw(errors[0], title=_("Invalid New Relieving Date"))

    def set_approver(self):
        if not self.employee and self.employee_resignation:
            self.employee = frappe.db.get_value("Employee Resignation", self.employee_resignation, "employee")

        if not self.employee:
            return

        # Routing comes from the resignation; supervisor and project manager come from the employee's current record
        resignation = frappe._dict()
        if self.employee_resignation:
            resignation = frappe.db.get_value(
                "Employee Resignation", self.employee_resignation,
                ["shift_working", "shift_category", "t4_route", "t4_admin",
                 "cleaning_head_supervisor", "security_manager", "supervisor", "project_manager"],
                as_dict=True,
            ) or frappe._dict()
            if resignation:
                self.is_corporate = 0 if resignation.shift_working else 1
                self.shift_category = resignation.shift_category
                self.t4_route = resignation.t4_route
                self.t4_admin = resignation.t4_admin
                self.cleaning_head_supervisor = resignation.cleaning_head_supervisor
                self.security_manager = resignation.security_manager

        from one_fm.utils import get_approver_user, get_project_manager_user

        self.supervisor = get_approver_user(self.employee, skip_shift_supervisor=True) or resignation.supervisor
        self.project_manager = get_project_manager_user(self.employee) or resignation.project_manager

        # Set Offboarding Officer — first user with that role
        if not self.get("offboarding_officer"):
            from frappe.utils.user import get_users_with_role
            om_users = get_users_with_role("Offboarding Officer")
            if om_users:
                self.offboarding_officer = om_users[0]

