import frappe
from frappe import _
from one_fm.api.v1.utils import response, not_own_employee_response

SALARY_SLIP_HR_ROLES = ("HR User", "HR Manager", "System Manager")
SALARY_SLIP_DETAIL_FIELDS = [
    "name", "employee", "employee_name", "start_date", "end_date", "posting_date",
    "status", "currency", "gross_pay", "total_deduction", "net_pay",
]

@frappe.whitelist()
def get_salary_slip_list(employee_id: str = None) -> dict:
    """This method returns the list of salary slips for a given employee.

    Args:
        employee_id (str): employee id of user.

    Returns:
         dict: {
			message (str): Brief message indicating the response,
			status_code (int): Status code of response.
			data (List[dict]): List of salary slip objects -> 
            [
                {
                    name,
                    start_date,
                    end_date,
                    status,
                    total_working_days,
                },
            ].
			error (str): Any error handled.
        }
    """
    try:
        if not employee_id:
            return response("Bad Request", 400, None, "employee_id required.")

        if not isinstance(employee_id, str):
            return response("Bad Request", 400, None, "employee_id must be of type str.")
        
        employee = frappe.db.get_value("Employee", {"employee_id": employee_id})

        if not employee:
            return response("Resource not found", 404, None, "No employee found with {employee_id}".format(employee_id=employee_id))
        
        salary_list = frappe.get_all("Salary Slip", filters={'employee': employee}, fields=["name", "start_date", "end_date", "status", "total_working_days"])
        
        if not salary_list or len(salary_list) == 0:
            return response("Resource not found", 404, None, "No salary slips found for user {employee_id}".format(employee_id=employee_id))
        
        return response("Success", 200, []) #salary_list)
    
    except Exception as error:
        frappe.log_error(title="API Salary Slip", message=frappe.get_traceback())
        return response("Internal Server Error", 500, None, error)

@frappe.whitelist()
def salary_slip_details(salary_slip_id: str = None) -> dict:
    """This method gets the details of a salary slip.

    Only the slip's own employee, or an HR User / HR Manager / System Manager who has
    read permission on the slip, may read it. Anyone else gets 403 and no data.

    Args:
        salary_slip_id (str, optional): name of the Salary Slip. Defaults to None.

    Returns:
        dict: {
            message (str): Brief message indicating the response,
			status_code (int): Status code of response.
            data (dict): name, employee, employee_name, start_date, end_date, posting_date,
                status, currency, gross_pay, total_deduction, net_pay, and the earnings and
                deductions rows as {salary_component, amount}.
            error (str): Any error handled.
        }
    """
    if not salary_slip_id:
        return response("Bad Request", 400, None, "salary_slip_id required.")

    if not isinstance(salary_slip_id, str):
        return response("Bad Request", 400, None, "salary_slip_id must be of type str.")
    
    try:
        slip = frappe.db.get_value("Salary Slip", salary_slip_id, SALARY_SLIP_DETAIL_FIELDS, as_dict=True)

        if not slip:
            return response("Resource not found", 404, None, "No record found with id {salary_slip_id}".format(salary_slip_id=salary_slip_id))

        # Only the Employee name is needed; get_own_employee also selects employee_id, a custom column.
        own_employee = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
        is_own_slip = bool(own_employee and own_employee == slip.employee)
        is_hr_reader = (
            not set(SALARY_SLIP_HR_ROLES).isdisjoint(frappe.get_roles())
            and frappe.has_permission("Salary Slip", "read", doc=salary_slip_id)
        )

        if not (is_own_slip or is_hr_reader):
            return not_own_employee_response()

        data = dict(slip)
        for table in ("earnings", "deductions"):
            data[table] = frappe.get_all(
                "Salary Detail",
                filters={"parent": salary_slip_id, "parenttype": "Salary Slip", "parentfield": table},
                fields=["salary_component", "amount"],
                order_by="idx asc",
            )

        return response("Success", 200, data)

    except Exception as error:
        frappe.log_error(title="API Salary Slip Details", message=frappe.get_traceback())
        return response("Internal Server Error", 500, None, error)
