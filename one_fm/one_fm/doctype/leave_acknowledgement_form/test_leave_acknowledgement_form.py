import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate

from one_fm.tests.utils import (
    get_test_employee, get_test_leave_type, create_test_leave_allocation,
    create_test_company
)
from frappe.automation.doctype.assignment_rule.assignment_rule import apply as apply_assignment_rule

class TestLeaveAcknowledgementForm(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        create_test_company()
        self.employee = get_test_employee()

        # Clean up existing data for test isolation
        frappe.db.delete("Leave Acknowledgement Form", {"employee": self.employee.name})
        frappe.db.delete("Leave Allocation", {"employee": self.employee.name})
        frappe.db.delete("Leave Ledger Entry", {"employee": self.employee.name})

        self.leave_type = get_test_leave_type(leave_type_name="Annual Leave", is_carry_forward=1)
        frappe.db.set_value("HR Settings", None, "annual_leave_threshold", 60)

    def tearDown(self):
        frappe.db.rollback()

    def test_set_previous_records_inactive(self):
        # Create a first form
        form1 = frappe.get_doc({
            "doctype": "Leave Acknowledgement Form",
            "employee": self.employee.name,
            "date": nowdate()
        }).insert(ignore_permissions=True)

        # Simulate workflow action that sets it as active
        frappe.db.set_value("Leave Acknowledgement Form", form1.name, "is_active", 1)

        # Create a second form and submit it
        form2 = frappe.get_doc({
            "doctype": "Leave Acknowledgement Form",
            "employee": self.employee.name,
            "date": nowdate()
        }).insert(ignore_permissions=True)
        form2.submit()

        # The first form should have become inactive after form2 is submitted
        self.assertEqual(frappe.db.get_value("Leave Acknowledgement Form", form1.name, "is_active"), 0)
        self.assertEqual(frappe.db.get_value("Leave Acknowledgement Form", form2.name, "is_active"), 0) # Initially 0 logically until approved

