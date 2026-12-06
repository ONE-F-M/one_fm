
import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate
from unittest.mock import patch, MagicMock

from one_fm.tests.utils import (
    get_test_employee, get_test_leave_type, create_test_leave_allocation,
    create_test_company, make_leave_application, make_employee, create_test_bed_space_type,
    create_test_accommodation_space_type, create_test_accommodation_unit, 
    create_test_accommodation_space, create_test_bed
)
from one_fm.one_fm.doctype.attendance_check.test_attendance_check import create_attendance_check_record

class TestLeaveApplicationOverride(FrappeTestCase):
    """
    Complete test suite for the approve_attendance_check method from Leave Application

    This method:
    1. Finds all draft Attendance Check records for the employee within the leave period
    2. Updates their attendance_status to 'On Leave'
    3. Applies workflow approval to each Attendance Check
    4. Handles errors gracefully and logs them
    """

    def setUp(self):
        """Set up test data before each test"""
        frappe.set_user("Administrator")
        create_test_company()
        # make_employee needs this Gender; it is rolled back with the rest in tearDown
        if not frappe.db.exists("Gender", "Female"):
            frappe.get_doc({"doctype": "Gender", "gender": "Female"}).insert(ignore_permissions=True)
        self.leave_type = get_test_leave_type()

        # Patch user throttle check to allow rapid test user creation
        self.throttle_patch = patch('frappe.core.doctype.user.user.throttle_user_creation')
        self.mock_throttle = self.throttle_patch.start()

    def create_test_employee_with_allocation(self, user_email=None):
        """Create a fresh employee with leave allocation for each test"""
        if user_email is None:
            user_email = f"test_emp_{frappe.utils.random_string(8)}@example.com"

        employee = make_employee(user_email, company="_Test Company")

        # Clean up any existing test data for this employee
        frappe.db.delete("Accommodation Checkin Checkout", {"employee": employee.name})
        frappe.db.delete("Attendance Check", {"employee": employee.name})
        frappe.db.delete("Leave Application", {"employee": employee.name})
        frappe.db.delete("Leave Allocation", {"employee": employee.name})

        # Create fresh leave allocation
        create_test_leave_allocation(
            employee=employee,
            leave_type=self.leave_type,
            from_date=add_days(nowdate(), -30),
            to_date=add_days(nowdate(), 60),
            new_leaves_allocated=75
        )
        
        return employee
    
    def tearDown(self):
        """Clean up after each test"""
        # Stop the throttle patch
        self.throttle_patch.stop()
        
        # Clean up test accommodation records (all test employees cleaned up with rollback)
        frappe.db.delete("Accommodation", {"accommodation": "Test Accommodation"})
        
        # Rollback will clean up all employee data, leave records, and comments
        frappe.db.rollback()
        frappe.set_user("Administrator")

    def _get_or_create_test_accommodation(self):
        """Helper to get or create test accommodation"""
        if not frappe.db.exists("Accommodation", "Test Accommodation"):
            test_accommodation = frappe.get_doc({
                "doctype": "Accommodation",
                "accommodation": "Test Accommodation",
                "company": "_Test Company",
                "capacity": 100,
                "type": "Building",
                "total_no_of_accommodation_unit": 10,
            }).insert(ignore_permissions=True)
            return test_accommodation
        else:
            return frappe.get_doc("Accommodation", "Test Accommodation")
    
    def _create_draft_attendance_check(self, employee_name, date, attendance_status="Absent"):
        """Helper to create a draft attendance check"""
        att_check_filters = {
            "employee": employee_name,
            "attendance_status": attendance_status
        }
        return create_attendance_check_record(att_check_filters, date)

    @patch("frappe.sendmail")
    def test_approve_leave_application_attendance_checks_approval(self, mock_sendmail):
        """Test 1: suite for approve_attendance_check method"""
        mock_sendmail.return_value = None
        employee = self.create_test_employee_with_allocation()
        
        leave_date = add_days(nowdate(), 1)
        attendance_check = self._create_draft_attendance_check(employee.name, leave_date)

        # Create approved leave application
        leave_application = make_leave_application(
            employee.name,
            leave_date,
            leave_date,
            self.leave_type.name
        )
        leave_application.save()

        self.apply_approve_workflow(leave_application)

        # Verify attendance check status updated to 'On Leave'
        attendance_check.reload()
        self.assertEqual(attendance_check.attendance_status, "On Leave")
        
        # Verify workflow applied (docstatus = 1)
        self.assertEqual(attendance_check.docstatus, 1)
        
        # Verify database committed
        db_check = frappe.db.get_value(
            "Attendance Check",
            attendance_check.name,
            ["attendance_status", "docstatus"],
            as_dict=True
        )
        self.assertEqual(db_check.attendance_status, "On Leave")
        self.assertEqual(db_check.docstatus, 1)
    
    @patch("frappe.sendmail")
    def test_approve_leave_application_multiple_attendance_checks_approval(self, mock_sendmail):
        """Test 2: Multi-day leave with multiple draft attendance checks"""
        mock_sendmail.return_value = None
        employee = self.create_test_employee_with_allocation()
        
        from_date = add_days(nowdate(), 1)
        to_date = add_days(nowdate(), 5)

        # Create attendance checks for all days in the range
        attendance_checks = []
        for i in range(5):
            date = add_days(from_date, i)
            att_check = self._create_draft_attendance_check(employee.name, date)
            attendance_checks.append(att_check)

        # Create approved leave application
        leave_application = make_leave_application(
            employee.name,
            from_date,
            to_date,
            self.leave_type.name,
        )

        leave_application.save()

        self.apply_approve_workflow(leave_application)
        
        # Verify all attendance checks are updated
        for att_check in attendance_checks:
            att_check.reload()
            self.assertEqual(att_check.attendance_status, "On Leave")
            self.assertEqual(att_check.docstatus, 1)

    @patch("frappe.sendmail")
    def test_partial_attendance_checks_in_range(self, mock_sendmail):
        """Test 3: Some days have attendance checks, some don't"""
        mock_sendmail.return_value = None
        employee = self.create_test_employee_with_allocation()
        
        from_date = add_days(nowdate(), 1)
        to_date = add_days(nowdate(), 5)

        # Create attendance checks only for days 1, 2
        check_1 = self._create_draft_attendance_check(employee.name, from_date)
        check_2 = self._create_draft_attendance_check(employee.name, add_days(from_date, 1))

        # Create approved leave application
        leave_application = make_leave_application(
            employee.name,
            from_date,
            to_date,
            self.leave_type.name
        )
        leave_application.save()

        self.apply_approve_workflow(leave_application)
        
        # Verify only existing checks are updated
        check_1.reload()
        check_2.reload()
        self.assertEqual(check_1.attendance_status, "On Leave")
        self.assertEqual(check_2.attendance_status, "On Leave")

        # Verify only 2 checks exist
        total_checks = frappe.db.count("Attendance Check", {
            "employee": employee.name,
            "date": ["between", [from_date, to_date]]
        })
        self.assertEqual(total_checks, 2)

    def apply_approve_workflow(self, doc):
        """Submit and approve through the Leave Application Lifecycle map (no assurance level, so it ends Approved)."""
        self.complete_task(doc, "Submit for Review")
        self.complete_task(doc, "Approve")

    def complete_task(self, doc, action):
        """Complete the waiting Processa task on the leave that offers `action`."""
        from processa.api.instances import complete_task, get_active_bpmn_tasks

        task = next(
            (
                t for t in get_active_bpmn_tasks("Leave Application", doc.name)
                if any(d.get("action") == action for d in t.get("task_actions_detail") or [])
            ),
            None,
        )
        self.assertTrue(task, f"No waiting task with action {action} on {doc.name}")
        complete_task(task["instance_name"], task["task_id"], frappe.as_json({"action": action}))
        doc.reload()

    @patch("frappe.sendmail")
    def test_reliever_assignment_created(self, mock_sendmail):
        """Test 10: Reliever assignment ToDo is created on Pending Reliever state"""
        mock_sendmail.return_value = None

        employee = self.create_test_employee_with_allocation()

        # Create a reliever employee
        # Create a reliever employee distinct from the main test employee
        reliever = make_employee("reliever@example.com")

        from_date = add_days(nowdate(), 1)
        
        leave_application = make_leave_application(
            employee.name,
            from_date,
            add_days(from_date, 2),
            self.leave_type.name
        )
        leave_application.custom_reliever_ = reliever.name
        leave_application.save()

        # Change state to Pending Reliever
        self.complete_task(leave_application, "Submit for Review")

        # Check if ToDo was created for the reliever
        todo = frappe.db.get_value("ToDo", {
            "reference_type": "Leave Application",
            "reference_name": leave_application.name,
            "allocated_to": reliever.user_id,
            "status": "Open"
        }, "name")

        self.assertTrue(todo, "ToDo should be created for the reliever")

        
    @patch("frappe.sendmail")
    def test_reliever_assignment_closed(self, mock_sendmail):
        """Test 11: Reliever assignment ToDo is closed when state changes from Pending Reliever"""
        mock_sendmail.return_value = None

        employee = self.create_test_employee_with_allocation()

        reliever = make_employee("reliever@example.com")
        from_date = add_days(nowdate(), 1)
        
        leave_application = make_leave_application(
            employee.name,
            from_date,
            add_days(from_date, 2),
            self.leave_type.name
        )
        leave_application.custom_reliever_ = reliever.name
        leave_application.save()

        # Move to Pending Reliever
        self.complete_task(leave_application, "Submit for Review")

        # Now move to next state (e.g. Approve -> Pending Approval)
        self.complete_task(leave_application, "Approve")

        # Check if ToDo is closed
        todo_status = frappe.db.get_value("ToDo", {
            "reference_type": "Leave Application",
            "reference_name": leave_application.name,
            "allocated_to": reliever.user_id
        }, "status")

        self.assertEqual(todo_status, "Closed", "ToDo for reliever should be closed")

    @patch("frappe.sendmail")
    def test_leave_approver_assignment_rule_triggers(self, mock_sendmail):
        """Test 12: the Pending Approver task gives the leave approver a ToDo"""
        mock_sendmail.return_value = None

        employee = self.create_test_employee_with_allocation()

        from_date = add_days(nowdate(), 1)
        leave_application = make_leave_application(
            employee.name,
            from_date,
            add_days(from_date, 2),
            self.leave_type.name
        )
        leave_application.save()

        # Set low assurance to allow Pending Approval
        frappe.db.set_value("Employee", employee.name, "custom_civil_id_assurance_level", "Low")

        # Move to Pending Approval
        self.complete_task(leave_application, "Submit for Review")

        # Check if ToDo is created for leave_approver
        todo = frappe.db.get_value("ToDo", {
            "reference_type": "Leave Application",
            "reference_name": leave_application.name,
            "allocated_to": leave_application.leave_approver,
            "status": "Open"
        }, "name")

        self.assertTrue(todo, "ToDo should be created for the leave approver via rule/logic")

    @patch("frappe.sendmail")
    def test_leave_application_pending_hr_assignment_rule(self, mock_sendmail):
        """Test 13: the Pending HR task gives the HR operator a ToDo"""
        mock_sendmail.return_value = None

        employee = self.create_test_employee_with_allocation()

        hr_operator = "hr_operator@test.com"
        if not frappe.db.exists("User", hr_operator):
            user = frappe.get_doc({
                "doctype": "User",
                "email": hr_operator,
                "first_name": "HR Operator",
                "enabled": 1,
            })
            user.insert(ignore_permissions=True)
        frappe.db.set_single_value("HR and Payroll Additional Settings", "default_leave_application_operator", hr_operator)

        from_date = add_days(nowdate(), 1)
        leave_application = make_leave_application(
            employee.name,
            from_date,
            add_days(from_date, 2),
            self.leave_type.name
        )
        reliever = make_employee("reliever@example.com")
        leave_application.custom_reliever_ = reliever.name
        leave_application.save()

        # Set civil ID assurance level to "Low" so approval transitions to Pending HR
        frappe.db.set_value("Employee", employee.name, "custom_civil_id_assurance_level", "Low")
        frappe.db.commit()

        # Apply workflow transitions to reach Pending HR state
        # Draft -> Pending Approval (Submit for Review)
        self.complete_task(leave_application, "Submit for Review")
        # Pending Approval -> Pending HR (Approve with Low assurance level)
        self.complete_task(leave_application, "Approve")
        self.complete_task(leave_application, "Approve")
        
        frappe.db.commit()
        leave_application.reload()
        
        # Check if ToDo is created for HR operator on Pending HR state
        todo = frappe.db.get_value("ToDo", {
            "reference_type": "Leave Application",
            "reference_name": leave_application.name,
            "allocated_to": hr_operator,
            "status": "Open"
        }, "name")
        self.assertTrue(todo, "ToDo should be created for HR operator on Pending HR state")


    @patch("frappe.sendmail")
    def test_leave_application_pending_hr_assignment_rule_manual(self, mock_sendmail):
        """Test 14: manual HR operator Assignment"""
        mock_sendmail.return_value = None

        employee = self.create_test_employee_with_allocation()

        hr_operator = "hr_operator@test.com"
        if not frappe.db.exists("User", hr_operator):
            user = frappe.get_doc({
                "doctype": "User",
                "email": hr_operator,
                "first_name": "HR Operator",
                "enabled": 1,
            })
            user.insert(ignore_permissions=True)
        frappe.db.set_single_value("HR and Payroll Additional Settings", "default_leave_application_operator", hr_operator)

        from_date = add_days(nowdate(), 1)
        leave_application = make_leave_application(
            employee.name,
            from_date,
            add_days(from_date, 2),
            self.leave_type.name
        )
        reliever = make_employee("reliever@example.com")
        leave_application.custom_reliever_ = reliever.name
        leave_application.save()

        # Set civil ID assurance level to trigger Pending HR transition
        frappe.db.set_value("Employee", employee.name, "custom_civil_id_assurance_level", "Medium")
        frappe.db.commit()

        # Use workflow transitions to reach Pending HR state
        self.complete_task(leave_application, "Submit for Review")
        self.complete_task(leave_application, "Approve")
        self.complete_task(leave_application, "Approve")
        
        frappe.db.commit()
        leave_application.reload()

        todo = frappe.db.get_value("ToDo", {
            "reference_type": "Leave Application",
            "reference_name": leave_application.name,
            "allocated_to": hr_operator,
            "status": "Open"
        }, "name")
        self.assertTrue(todo, "ToDo should be created for HR operator on Pending HR state")


    def test_leave_application_on_cancel_reverses_ledger_and_attendance(self):
        """on_cancel keeps the ledger reversal and the Attendance cancel; the rest runs in Apply Leave Cancellation Updates."""
        import one_fm.utils as one_fm_utils
        from one_fm.overrides.leave_application import LeaveApplicationOverride

        self.assertFalse(hasattr(one_fm_utils, "leave_application_on_cancel"))

        doc = frappe.new_doc("Leave Application")
        with patch.object(LeaveApplicationOverride, "create_leave_ledger_entry") as mock_ledger, \
             patch.object(LeaveApplicationOverride, "cancel_attendance") as mock_attendance, \
             patch("frappe.db.set_value") as mock_set_value:
            doc.on_cancel()

        mock_ledger.assert_called_once_with(submit=False)
        mock_attendance.assert_called_once()
        mock_set_value.assert_not_called()

    def _make_accommodation_leave_movement(self, employee, leave_application, alm_type="OUT", submit=True):
        """Create an Accommodation Leave Movement linked to a Leave Application."""
        alm = frappe.get_doc({
            "doctype": "Accommodation Leave Movement",
            "type": alm_type,
            "employee": employee.name,
            "full_name": employee.employee_name,
            "leave_application": leave_application,
            "checkin_checkout_date_time": add_days(nowdate(), -1),
        })
        alm.flags.ignore_validate = True
        alm.insert(ignore_permissions=True)
        if submit:
            alm.flags.ignore_validate = True
            alm.submit()
        return alm

    def _make_approved_leave(self, employee):
        """Create and approve a Leave Application for the given employee."""
        from_date = add_days(nowdate(), 1)
        leave_application = make_leave_application(
            employee.name, from_date, add_days(from_date, 2), self.leave_type.name
        )
        leave_application.save()
        self.apply_approve_workflow(leave_application)
        leave_application.reload()
        return leave_application

    @patch("frappe.sendmail")
    def test_cannot_cancel_leave_with_submitted_alm(self, mock_sendmail):
        """Test 15: A submitted ALM blocks cancellation; the leave stays Approved."""
        mock_sendmail.return_value = None
        employee = self.create_test_employee_with_allocation()
        leave_application = self._make_approved_leave(employee)

        self._make_accommodation_leave_movement(
            employee, leave_application.name, alm_type="OUT", submit=True
        )

        # The guard now lives in the Validate Leave Cancellation script, not in before_cancel.
        from one_fm.tests.test_leave_cancellation_processa_scripts import run, VALIDATE, REASON_OK

        leave_application.db_set("custom_reason_for_cancel", REASON_OK)
        self.assertFalse(run(VALIDATE, leave_application)["cancel_allowed"])

        # The Leave Application remains in its Approved / submitted state.
        state, docstatus = frappe.db.get_value(
            "Leave Application", leave_application.name, ["workflow_state", "docstatus"]
        )
        self.assertEqual(docstatus, 1, "Leave should remain submitted after blocked cancellation")
        self.assertEqual(state, "Approved", "Leave should remain in Approved state")

    @patch("frappe.sendmail")
    def test_cannot_cancel_leave_with_draft_alm(self, mock_sendmail):
        """Test 16: A draft (unsubmitted) ALM also blocks cancellation."""
        mock_sendmail.return_value = None
        employee = self.create_test_employee_with_allocation()
        leave_application = self._make_approved_leave(employee)

        self._make_accommodation_leave_movement(
            employee, leave_application.name, alm_type="IN", submit=False
        )

        from one_fm.tests.test_leave_cancellation_processa_scripts import run, VALIDATE, REASON_OK

        leave_application.db_set("custom_reason_for_cancel", REASON_OK)
        self.assertFalse(run(VALIDATE, leave_application)["cancel_allowed"])

    @patch("frappe.sendmail")
    def test_can_cancel_leave_when_all_alm_cancelled(self, mock_sendmail):
        """Test 17: Once every linked ALM is cancelled, the guard allows cancellation."""
        mock_sendmail.return_value = None
        employee = self.create_test_employee_with_allocation()
        leave_application = self._make_approved_leave(employee)

        alm = self._make_accommodation_leave_movement(
            employee, leave_application.name, alm_type="OUT", submit=True
        )
        alm.cancel()

        # No non-cancelled movement remains, so the guard must not raise.
        from one_fm.tests.test_leave_cancellation_processa_scripts import run, VALIDATE, REASON_OK

        leave_application.db_set("custom_reason_for_cancel", REASON_OK)
        self.assertTrue(
            run(VALIDATE, leave_application)["cancel_allowed"],
            "Cancellation should be allowed when all linked ALMs are cancelled",
        )

    @patch("frappe.sendmail")
    def test_can_cancel_leave_with_no_alm(self, mock_sendmail):
        """Test 18: A leave with no linked ALM records is unaffected by the guard."""
        mock_sendmail.return_value = None
        employee = self.create_test_employee_with_allocation()
        leave_application = self._make_approved_leave(employee)

        from one_fm.tests.test_leave_cancellation_processa_scripts import run, VALIDATE, REASON_OK

        leave_application.db_set("custom_reason_for_cancel", REASON_OK)
        self.assertTrue(
            run(VALIDATE, leave_application)["cancel_allowed"],
            "Cancellation should be allowed when no ALM records are linked",
        )

    # --- WI-005237: Attendance is marked synchronously and can be repaired -----------------

    HOLIDAYS = "one_fm.overrides.leave_application.get_holidays_for_employee"

    def _make_approved_leave_of_days(self, employee, days):
        """An Approved, submitted Annual Leave of `days` days starting tomorrow (no workflow)."""
        from_date = add_days(nowdate(), 1)
        leave = make_leave_application(
            employee.name, from_date, add_days(from_date, days - 1), self.leave_type.name
        )
        frappe.db.set_value(
            "Leave Application", leave.name,
            {"docstatus": 1, "status": "Approved", "total_leave_days": days},
        )
        leave.reload()
        return leave

    def _add_ledger_entry(self, leave):
        """The Leave Ledger Entry a real approval posts; the repair only picks up leaves that have one."""
        entry = frappe.get_doc({
            "doctype": "Leave Ledger Entry",
            "employee": leave.employee,
            "leave_type": leave.leave_type,
            "transaction_type": "Leave Application",
            "transaction_name": leave.name,
            "leaves": -1 * leave.total_leave_days,
            "from_date": leave.from_date,
            "to_date": leave.to_date,
            "company": leave.company,
            "docstatus": 1,
        })
        entry.db_insert()
        return entry

    def _live_attendance(self, employee, leave):
        return frappe.get_all(
            "Attendance",
            filters={
                "employee": employee.name,
                "attendance_date": ["between", [leave.from_date, leave.to_date]],
                "docstatus": ["!=", 2],
            },
            fields=["name", "attendance_date", "status"],
        )

    def test_long_leave_marks_attendance_immediately_without_enqueue(self):
        """(a) A leave longer than 20 days is marked in the call itself, not in a background job."""
        employee = self.create_test_employee_with_allocation()
        leave = self._make_approved_leave_of_days(employee, 25)

        with patch("frappe.enqueue") as mock_enqueue, patch(self.HOLIDAYS, return_value=[]):
            leave.update_attendance()

        from one_fm.overrides.leave_application import update_attendance_recods
        enqueued = [c.args[0] if c.args else c.kwargs.get("method") for c in mock_enqueue.call_args_list]
        self.assertNotIn(update_attendance_recods, enqueued)
        rows = self._live_attendance(employee, leave)
        self.assertEqual(len(rows), 25)
        self.assertTrue(all(row.status == "On Leave" for row in rows))

    def test_update_attendance_twice_creates_no_duplicates(self):
        """(b) Running the update again does not add Attendance rows."""
        employee = self.create_test_employee_with_allocation()
        leave = self._make_approved_leave_of_days(employee, 5)

        with patch(self.HOLIDAYS, return_value=[]):
            leave.update_attendance()
            leave.update_attendance()

        self.assertEqual(len(self._live_attendance(employee, leave)), 5)

    def test_annual_leave_marks_holidays_as_holiday(self):
        """(c) Holiday dates in an Annual Leave are marked Holiday, the other dates On Leave."""
        employee = self.create_test_employee_with_allocation()
        leave = self._make_approved_leave_of_days(employee, 5)
        holiday = add_days(leave.from_date, 2)

        with patch(self.HOLIDAYS, return_value=[frappe._dict(holiday_date=holiday)]):
            leave.update_attendance()

        statuses = {str(row.attendance_date): row.status for row in self._live_attendance(employee, leave)}
        self.assertEqual(len(statuses), 5)
        self.assertEqual(statuses[str(holiday)], "Holiday")
        self.assertEqual(sorted(set(v for k, v in statuses.items() if k != str(holiday))), ["On Leave"])

    def test_error_while_marking_reaches_the_caller(self):
        """(d) A failure in marking is not swallowed, so the Processa step shows it and can be retried."""
        from one_fm.overrides.leave_application import LeaveApplicationOverride

        employee = self.create_test_employee_with_allocation()
        leave = self._make_approved_leave_of_days(employee, 25)

        with patch("frappe.enqueue"), patch(self.HOLIDAYS, return_value=[]), \
             patch.object(LeaveApplicationOverride, "create_or_update_attendance",
                          side_effect=RuntimeError("marking failed")):
            with self.assertRaises(RuntimeError):
                leave.update_attendance()

    def test_repair_finds_and_fills_gap_and_skips_complete_leave(self):
        """(e) get_leaves_missing_attendance lists the leave with a gap only; repair fills the gap."""
        from one_fm.overrides.leave_application import (
            get_leaves_missing_attendance, repair_missing_leave_attendance,
        )

        employee_gap = self.create_test_employee_with_allocation()
        employee_full = self.create_test_employee_with_allocation()
        leave_gap = self._make_approved_leave_of_days(employee_gap, 5)
        leave_full = self._make_approved_leave_of_days(employee_full, 5)
        self._add_ledger_entry(leave_gap)
        self._add_ledger_entry(leave_full)

        with patch(self.HOLIDAYS, return_value=[]):
            leave_full.update_attendance()
            leave_gap.update_attendance()

        # Cancel one day of the gap leave: cancelled Attendance does not count as marked.
        frappe.db.set_value("Attendance", self._live_attendance(employee_gap, leave_gap)[0].name, "docstatus", 2)
        self.assertEqual(len(self._live_attendance(employee_gap, leave_gap)), 4)

        from_date = str(leave_gap.from_date)
        names = [row.name for row in get_leaves_missing_attendance(from_date)]
        self.assertIn(leave_gap.name, names)
        self.assertNotIn(leave_full.name, names)

        with patch(self.HOLIDAYS, return_value=[]), patch("frappe.db.commit"):
            summary = repair_missing_leave_attendance(from_date)

        self.assertIn(leave_gap.name, summary["repaired"])
        self.assertNotIn(leave_full.name, summary["repaired"] + summary["failed"])
        self.assertEqual(len(self._live_attendance(employee_gap, leave_gap)), 5)
        self.assertNotIn(leave_gap.name, [row.name for row in get_leaves_missing_attendance(from_date)])

    def test_repair_continues_after_one_leave_fails(self):
        """(e) One failing leave is logged with its name and the others are still repaired."""
        import one_fm.overrides.leave_application as leave_module

        employee_bad = self.create_test_employee_with_allocation()
        employee_good = self.create_test_employee_with_allocation()
        leave_bad = self._make_approved_leave_of_days(employee_bad, 3)
        leave_good = self._make_approved_leave_of_days(employee_good, 3)
        self._add_ledger_entry(leave_bad)
        self._add_ledger_entry(leave_good)
        real_update = leave_module.repair_leave_attendance_records

        def flaky_update(doc):
            if doc.name == leave_bad.name:
                raise RuntimeError("boom")
            return real_update(doc)

        with patch(self.HOLIDAYS, return_value=[]), patch("frappe.db.commit"), \
             patch("frappe.log_error") as mock_log_error, \
             patch.object(leave_module, "repair_leave_attendance_records", side_effect=flaky_update):
            summary = leave_module.repair_missing_leave_attendance(str(leave_bad.from_date))

        self.assertIn(leave_bad.name, summary["failed"])
        self.assertIn(leave_good.name, summary["repaired"])
        self.assertEqual(len(self._live_attendance(employee_good, leave_good)), 3)
        self.assertEqual(len(self._live_attendance(employee_bad, leave_bad)), 0)
        titles = [call.kwargs.get("title", "") for call in mock_log_error.call_args_list]
        self.assertTrue(any(leave_bad.name in title for title in titles))

    def test_repair_refuses_user_without_hr_role(self):
        """(f) The whitelisted repair is limited to System Manager and HR Manager."""
        from one_fm.overrides.leave_application import repair_missing_leave_attendance

        # is_whitelisted raises PermissionError when the function is not whitelisted
        frappe.is_whitelisted(repair_missing_leave_attendance)
        employee = self.create_test_employee_with_allocation()

        frappe.set_user(employee.user_id)
        # frappe.only_for returns early when in_test is set, so switch it off for this check
        frappe.flags.in_test = False
        try:
            with self.assertRaises(frappe.PermissionError):
                repair_missing_leave_attendance("2999-01-01")
        finally:
            frappe.flags.in_test = True

        frappe.set_user("Administrator")
        self.assertEqual(
            repair_missing_leave_attendance("2999-01-01"), {"repaired": [], "failed": []}
        )

    def test_repair_keeps_real_attendance_and_converts_absent(self):
        """(g) The repair fills missing dates and converts Absent, but never overwrites Present or Day Off."""
        from one_fm.overrides.leave_application import repair_missing_leave_attendance

        employee = self.create_test_employee_with_allocation()
        leave = self._make_approved_leave_of_days(employee, 5)
        self._add_ledger_entry(leave)
        with patch(self.HOLIDAYS, return_value=[]):
            leave.update_attendance()

        rows = sorted(self._live_attendance(employee, leave), key=lambda r: r.attendance_date)
        present, day_off, absent, missing = rows[0], rows[1], rows[2], rows[3]
        frappe.db.set_value("Attendance", present.name, "status", "Present")
        frappe.db.set_value("Attendance", day_off.name, "status", "Day Off")
        frappe.db.set_value("Attendance", absent.name, "status", "Absent")
        frappe.db.set_value("Attendance", missing.name, "docstatus", 2)

        with patch(self.HOLIDAYS, return_value=[]), patch("frappe.db.commit"):
            summary = repair_missing_leave_attendance(str(leave.from_date))

        self.assertIn(leave.name, summary["repaired"])
        statuses = {str(r.attendance_date): r.status for r in self._live_attendance(employee, leave)}
        self.assertEqual(len(statuses), 5)
        self.assertEqual(statuses[str(present.attendance_date)], "Present")
        self.assertEqual(statuses[str(day_off.attendance_date)], "Day Off")
        self.assertEqual(statuses[str(absent.attendance_date)], "On Leave")
        self.assertEqual(statuses[str(missing.attendance_date)], "On Leave")

    def test_repair_skips_approved_leave_without_ledger_entry(self):
        """(h) An Approved leave with no Leave Ledger Entry is inconsistent and is not repaired."""
        from one_fm.overrides.leave_application import get_leaves_missing_attendance

        employee = self.create_test_employee_with_allocation()
        leave = self._make_approved_leave_of_days(employee, 3)
        names = [row.name for row in get_leaves_missing_attendance(str(leave.from_date))]
        self.assertNotIn(leave.name, names)

        self._add_ledger_entry(leave)
        names = [row.name for row in get_leaves_missing_attendance(str(leave.from_date))]
        self.assertIn(leave.name, names)

    def test_action_set_to_try_again_when_employee_not_reached(self):
        """When the employee could not be reached and Action is empty, it defaults to 'Try Again'."""
        doc = frappe.new_doc("Leave Application")
        doc.custom_could_the_employee_be_reached = "No"
        doc.custom_action = None

        doc.set_action_on_unreachable()

        self.assertEqual(doc.custom_action, "Try Again")

    def test_action_not_overwritten_when_already_set(self):
        """An existing Action is preserved (auto-set only fills an empty Action)."""
        doc = frappe.new_doc("Leave Application")
        doc.custom_could_the_employee_be_reached = "No"
        doc.custom_action = "Try Again"

        doc.set_action_on_unreachable()

        self.assertEqual(doc.custom_action, "Try Again")

    def test_action_and_reason_cleared_when_employee_reached(self):
        """When the employee was reached, the retry Action and not-reached reason are reset."""
        doc = frappe.new_doc("Leave Application")
        doc.custom_could_the_employee_be_reached = "Yes"
        doc.custom_action = "Try Again"
        doc.custom_reason_employee_not_reached = "Called on 2026-07-10 10:00, no answer"

        doc.set_action_on_unreachable()

        self.assertIsNone(doc.custom_action)
        self.assertIsNone(doc.custom_reason_employee_not_reached)
