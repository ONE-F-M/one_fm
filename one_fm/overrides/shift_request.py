import json

import frappe
from frappe.utils import cstr
from hrms.hr.doctype.shift_request.shift_request import ShiftRequest

from one_fm.api.notification import get_employee_user_id
from one_fm.operations.doctype.operations_shift.operations_shift import get_supervisor_operations_shifts
from one_fm.utils import get_approver


class ShiftRequestOverride(ShiftRequest):
    """The Shift Request Lifecycle map does this work; these stop the HRMS versions."""

    def on_submit(self):
        pass

    def on_cancel(self):
        pass

    def validate_approver(self):
        pass

    def validate_default_shift(self):
        pass


@frappe.whitelist()
def fetch_approver(doc):
    doc = frappe._dict(json.loads(doc))
    employee_user_id = get_employee_user_id(doc.employee)
    approver = get_approver(doc.employee)
    approver_user_id = get_employee_user_id(approver)
    other_approvers = []
    if doc.department == "Operations - ONEFM":
        other_approvers =[user.approver for user in frappe.get_all("Department Approver", filters={"parent": doc.department, "parentfield": "shift_request_approver"}, fields=["approver"]) if user.approver != employee_user_id and user.approver != approver_user_id]

    if approver_user_id:
        return [approver_user_id] + other_approvers


def fill_to_date(doc, method):
    if not doc.to_date:
        doc.to_date = doc.from_date


def _get_employee_from_user(user):
    employee_docname = frappe.db.get_value("Employee", {"user_id": user})
    return employee_docname if employee_docname else None


def get_manager(doctype, employee):
    """Return the instances of the doctype where the employee is the supervisor

    Args:
        doctype : Valid Doctype
        employee (_type_): Valid Employee ID

    Returns:
        _type_: _description_
    """
    if doctype == "Operations Shift":
        return get_supervisor_operations_shifts(employee)

    else:
        field_map = {"Project": "project_manager", "Operations Site": "site_supervisor"}
        if doctype in field_map:
            values = frappe.get_all(doctype, {field_map[doctype]:employee},['name'])
            if values:
                return [i.name for i in values]


@frappe.whitelist()
def fetch_employee_details(employee):
    emp_data = frappe.get_all("Employee", {'name': employee},
                              ['employee_name', 'company', 'shift', 'site', 'project', 'default_shift', 'department'])
    return emp_data[0] if emp_data else []


@frappe.whitelist()
def get_employees(doctype, txt, searchfield, start, page_len, filters):
    """Return active employees for the Shift Request form: all of them for HR, otherwise the user and the staff they manage."""
    frappe.has_permission("Shift Request", "create", throw=True)
    Employee = frappe.qb.DocType("Employee")
    query = (
        frappe.qb.from_(Employee)
        .select(Employee.name, Employee.employee_name, Employee.employee_id)
        .where(Employee.status == "Active")
    )
    if txt:
        query = query.where(
            Employee.name.like(f"%{txt}%")
            | Employee.employee_name.like(f"%{txt}%")
            | Employee.employee_id.like(f"%{txt}%")
        )

    employee_master_roles = frappe.get_all(
        "ONEFM Document Access Roles Detail",
        {"parent": "ONEFM General Setting", "parentfield": "employee_master_role"},
        pluck="role",
    ) or ["HR Manager", "HR User"]
    if set(employee_master_roles).isdisjoint(frappe.get_roles()):
        employee = _get_employee_from_user(frappe.session.user)
        if not employee:
            return ()
        managed = (Employee.name == employee) | (Employee.reports_to == employee)
        for doctype_name, field in (("Operations Shift", Employee.shift), ("Operations Site", Employee.site), ("Project", Employee.project)):
            names = get_manager(doctype_name, employee)
            if names:
                managed |= field.isin(names)
        query = query.where(managed)

    return query.run()


@frappe.whitelist()
def get_operations_role(doctype, txt, searchfield, start, page_len, filters):
    frappe.has_permission("Shift Request", "create", throw=True)
    shift = cstr(filters.get("operations_shift"))
    if not shift:
        return []
    return frappe.get_all("Operations Role", filters={"shift": shift}, fields=["name"], as_list=True)
