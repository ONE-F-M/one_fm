import frappe
from frappe import _
from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on, get_leave_allocation_records, get_leave_details
from datetime import date
import datetime
import collections
from one_fm.api.api import upload_file
from one_fm.api.tasks import get_action_user,get_notification_user
from one_fm.api.v1.utils import has_employee_access, response, validate_date
from frappe.utils import cint, cstr, getdate
from one_fm.utils import check_if_backdate_allowed
from one_fm.api.utils import validate_sick_leave_attachment

@frappe.whitelist()
def get_leave_detail(employee_id: str = None, leave_id: str = None) -> dict:
    """This method gets the leave data for a specific employee.

    Args:
        employee_id (str, optional): The employee ID of user.
        leave_id (str, optional): Leave ID of a specific leave application. Defaults to None.

    Returns:
        dict: {
            message (str): Brief message indicating the response,
			status_code (int): Status code of response.
            data (dict): Leave data,
            error (str): Any error handled.
        }
    """
    if not employee_id:
        return response("Bad Request", 400, None, "employee_id required.")

    if not isinstance(employee_id, str):
        return response("Bad Request", 400, None, "employee_id must be of type str.")

    if leave_id and not isinstance(leave_id, str):
        return response("Bad Request", 400, None, "leave_id must be of type str.")

    try:
        employee = frappe.db.get_value("Employee", {'employee_id':employee_id})

        if not employee:
            return response("Resource Not Found", 404, None, "No employee record found for {employee_id}".format(employee_id=employee_id))

        if not leave_id:
            leave_list = frappe.get_all("Leave Application", {'employee':employee},
                ["name", "leave_type", "status", "from_date", "total_leave_days", "leave_approver", "posting_date"])
            if leave_list and len(leave_list) > 0:
                return response("Success", 200, leave_list)
            else:
                return response("Resource Not Found", 404, None, "No leaves found for {employee_id}".format(employee_id=employee_id))

        elif leave_id:
            leave_details = frappe.get_doc("Leave Application", leave_id)
            if leave_details.leave_approver == frappe.session.user:
                is_leave_approver = 1
            else:
                is_leave_approver = 0
            data = leave_details.as_dict()
            data.update({"is_leave_approver":is_leave_approver})

            if leave_details:
                return response("Success", 200, data)
            else:
                return response("Resource Not Found", 404, None, "No leave data found for {leave_id}".format(leave_id=leave_id))

    except Exception as error:
        return response("Internal Server Error", 500, None, error)

@frappe.whitelist()
def approver_leave() -> dict:
    """This method gets the list of leave application, where the current user is the leave approver.

    Returns:
        dict: {
            message (str): Brief message indicating the response,
			status_code (int): Status code of response.
            data (dict): list of leave application,
            error (str): Any error handled.
        }
    """

    try:
        leave_data = frappe.get_all("Leave Application", filters={'leave_approver':frappe.session.user}, fields=["name","leave_type", "status","from_date", "total_leave_days"] )

        if leave_data:
            return response("Success", 200, leave_data)
        else:
            return response("Resource Not Found", 404, None, "No leave data found")

    except Exception as error:
        return response("Internal Server Error", 500, None, error)

@frappe.whitelist()
def get_leave_balance(employee_id: str = None, leave_type: str = None) -> dict:
    """This method gets the leave balance data for a specific employee.

    Args:
        employee_id (str, optional): employee_id of user.
        leave_type (str, optional): Type of leave to fetch leave balance for.

    Returns:
        dict: {
            message (str): Brief message indicating the response,
			status_code (int): Status code of response.
            data (dict): Leave balance.
            error (str): Any error handled.
        }
    """
    return response("Success", 200, [])
    if not employee_id:
        return response("Bad Request", 400, None, "employee_id required.")

    # if not leave_type:
    #     return response("Bad Request", 400, None, "leave_type required.")

    if not isinstance(employee_id, str):
        return response("Bad Request", 400, None, "employee_id must be of type str.")

    if not isinstance(leave_type, str):
        return response("Bad Request", 400, None, "leave_type must be of type str.")

    today=date.today()

    try:
        employee = frappe.db.get_value("Employee", {"employee_id": employee_id})

        if not employee:
            return response("Resource Not Found", 404, None, "No employee found with {employee_id}".format(employee_id=employee_id))

        allocation_records = get_leave_details(employee, today)
        leave_type = leave_type.title()
        if allocation_records["leave_allocation"]:
            if leave_type:
                if allocation_records["leave_allocation"].get(leave_type):
                    leave_balance = allocation_records['leave_allocation'][leave_type]
                    leave_balance['leave_type'] = leave_type
                    return response("Success", 200, leave_balance)
                else:
                    response("Resource Not Found", 404, None, "No {leave_type} allocated to {employee}".format(
                        employee=employee_id, leave_type=leave_type))
            else:
                leave_balance = allocation_records['leave_allocation']
                return response("Success", 200, leave_balance)
        else:
            return response("Resource Not Found", 404, None, "No allocated to {employee}".format(
                employee=employee_id))

    except Exception as error:
        return response("Internal Server Error", 500, None, error)

@frappe.whitelist()
def get_leave_types(employee_id: str = None) -> dict:
    """This method gets the leave types from the leave allocated to a specific employee.

    Args:
        employee_id (str): employee id of user.

    Returns:
        dict: {
            message (str): Brief message indicating the response,
			status_code (int): Status code of response.
            data (List): List of leave types,
            error (str): Any error handled.
        }
    """

    if not employee_id:
        return response("Bad Request", 400, None, "employee_id required.")

    if not isinstance(employee_id, str):
        return response("Bad Request", 400, None, "employee_id must be of type str")

    try:
        employee = frappe.db.get_value("Employee", {"employee_id": employee_id})

        if not employee:
            return response("Resource Not Found", 404, None, "No employee found with {employee_id}".format(employee_id=employee_id))

        leave_types_set = set()
        leave_type_list = frappe.get_list("Leave Allocation", {"employee": employee}, 'leave_type')

        if not leave_type_list or len(leave_type_list) == 0:
            return response("Resource Not Found", 404, None, "No leave allocated to {employee}".format(employee=employee_id))

        for leave_type in leave_type_list:
            leave_types_set.add(leave_type.leave_type)

        return response("Success", 200, list(leave_types_set))

    except Exception as error:
        return response("Internal Server Error", 500, None, error)

@frappe.whitelist()
def create_new_leave_application(employee_id: str = None, from_date: str = None, to_date: str = None, leave_type: str = None, reason: str = None, proof_document = {}) -> dict:
    """[summary]
    Args:
        employee (str): Employee record name.
        from_date (str): Start date => yyyy-mm-dd
        to_date (str): End date => yyyy-mm-dd
        leave_type (str): Type of leave
        reason (str): Reason for leave
    Returns:
        dict: {
            message (str): Brief message indicating the response,
			status_code (int): Status code of response.
            data (dict): Leave application that was created,
            error (str): Any error handled.
        }
    """
    if not employee_id:
        return response("Bad Request", 400, None, "employee_id required.")

    if not from_date:
        return response("Bad Request", 400, None, "from_date required.")

    if not to_date:
        return response("Bad Request", 400, None, "to_date required.")

    if not leave_type:
        return response("Bad Request", 400, None, "leave_type required.")

    if not reason:
        return response("Bad Request", 400, None, "reason required.")

    if not isinstance(employee_id, str):
        return response("Bad Request", 400, None, "employee_id must be of type str")

    if not isinstance(from_date, str):
        return response("Bad Request", 400, None, "from_date must be of type str.")

    if not validate_date(from_date):
        return response("Bad Request", 400, None, "from_date must be of format yyyy-mm-dd.")

    if not validate_date(to_date):
        return response("Bad Request", 400, None, "to_date must be of format yyyy-mm-dd.")

    if not isinstance(to_date, str):
        return response("Bad Request", 400, None, "to_date must be of type str.")

    if not isinstance(leave_type, str):
        return response("Bad Request", 400, None, "leave_type must be of type str.")

    if not isinstance(reason, str):
        return response("Bad Request", 400, None, "reason must be of type str.")

    if proof_document_required_for_leave_type(leave_type) and not proof_document:
        return response("Bad Request", 400, None, "Leave type requires a proof_document.")

    if not check_if_backdate_allowed(leave_type, from_date):
        return response("Bad Request", 400, None, "You are not allowed to apply for later or previous date.")

    try:
        from pathlib import Path
        import hashlib
        import base64, json

        employee = frappe.db.get_value("Employee", {"employee_id": employee_id})
        if not employee:
            return response("Resource Not Found", 404, None, "No employee found with {employee_id}".format(employee_id=employee_id))

        employee_doc = frappe.get_doc("Employee", employee)
        leave_approver = _get_leave_approver(employee)

        if not leave_approver:
            return response("Resource Not Found", 404, None, "No leave approver found for {employee}.".format(employee=employee_id))

        if frappe.db.exists("Leave Application", {'employee': employee,'from_date': ['>=', to_date],'to_date' : ['>=', from_date]}):
            return response("Duplicate", 422, None, "Leave application already created for {employee}".format(employee=employee_id))
        attachment_paths = []
        doc = new_leave_application(employee, from_date, to_date, leave_type, "Open", reason, leave_approver, attachment_paths)
        if proof_document_required_for_leave_type(leave_type):
            proof_doc_json = json.loads(proof_document)
            for proof_doc in proof_doc_json:
                attachment = proof_doc['attachment']
                attachment_name = proof_doc['attachment_name']
                if not attachment or not attachment_name:
                    return response('proof_document key requires attachment and attachment_name', {}, 400)

                file_ext = "." + attachment_name.split(".")[-1]
                content = base64.b64decode(attachment)
                filename = hashlib.md5((attachment_name + str(datetime.datetime.now())).encode('utf-8')).hexdigest() + file_ext

                # Path(frappe.utils.cstr(frappe.local.site)+f"/public/files/leave-application/{employee_doc.user_id}").mkdir(parents=True, exist_ok=True)
                Path(frappe.utils.cstr(frappe.local.site)+f"/private/files/leave-application/{employee_doc.user_id}").mkdir(parents=True, exist_ok=True)
                # OUTPUT_FILE_PATH = frappe.utils.cstr(frappe.local.site)+f"/public/files/leave-application/{employee_doc.user_id}/{filename}"
                OUTPUT_FILE_PATH = frappe.utils.cstr(frappe.local.site)+f"/private/files/leave-application/{employee_doc.user_id}/{filename}"
                file_ = upload_file(doc, "attachments", filename, OUTPUT_FILE_PATH, content, is_private=True)
                leave_doc = frappe.get_doc("Leave Application",doc.get('name'))
                leave_doc.append('proof_documents',{"attachments":file_.file_url})
                leave_doc.save()
                if not validate_sick_leave_attachment(leave_doc):
                    return response("Internal Server Error", 500, None, "Error while attaching document to form")
                frappe.db.commit()
                # with open(OUTPUT_FILE_PATH, "wb") as fh:
                #     fh.write(content)

                # attachment_paths.append(f"/private/files/leave-application/{employee_doc.user_id}/{filename}")
        

        # if attachment_paths:
            # upload_file(doc, "proof_document", filename, attachment_path, content, is_private=True)

        return response("Success", 201, doc)
    
    except Exception as error:
        frappe.log_error(message=str(error), title='Leave API')
        return response("Internal Server Error", 500, None, error)
    

def new_leave_application(employee: str, from_date: str,to_date: str,leave_type: str,status:str, reason: str,leave_approver: str, attachment_paths = []) -> dict:

    leave = frappe.new_doc("Leave Application")
    leave.employee=employee
    leave.leave_type=leave_type
    leave.from_date=from_date
    leave.to_date=to_date
    leave.description=reason or "None"
    leave.follow_via_email=1
    leave.source = 'V2'
    leave.status=status
    leave.leave_approver = leave_approver
    leave.save(ignore_permissions=True)
    # Complete the Draft task the Leave Application Lifecycle process opened on insert.
    from one_fm.api.v1.leave_application import complete_leave_task, get_waiting_leave_task
    task = get_waiting_leave_task(leave.name, "Submit for Review")
    if not task:
        frappe.throw(_("Leave Application {0} was saved as a draft but could not be submitted for review.").format(leave.name))
    complete_leave_task(task, "Submit for Review")
    leave.reload()
    return leave.as_dict()





@frappe.whitelist()
def fetch_leave_approver(employee: str) -> str:
    """This function fetches the leave approver for a given employee.
    The leave approver is fetched  either Report_to or Leave Approver.
    But, if both don't exist, Operation manager is the Leave Approver.

    Args:
        employee (str): The employee record name

    Returns:
        str: user id of leave approver
    """
    if not has_employee_access(employee):
        frappe.throw(_("You can only do this for your own account."), frappe.PermissionError)

    return _get_leave_approver(employee)


def _get_leave_approver(employee: str) -> str:
    reports_to = frappe.get_value("Employee", employee, ["reports_to"])
    employee_shift = frappe.get_list("Shift Assignment",fields=["*"],filters={"employee":employee}, order_by='creation desc',limit_page_length=1)
    if reports_to:
        approver = frappe.get_value("Employee", reports_to, ["user_id"])
    elif len(employee_shift) > 0 and employee_shift[0].shift:
        approver, Role = get_action_user(employee,employee_shift[0].shift)
    else:
        approver = None
    return approver


def proof_document_required_for_leave_type(leave_type):
    if int(frappe.db.get_value("Leave Type", {'name': leave_type}, "is_proof_document_required")):
        return True

    return False

@frappe.whitelist()
def leave_approver_action(leave_id: str,status: str) -> dict:
    try:
        from one_fm.api.v1.leave_application import complete_leave_task, get_waiting_leave_task

        doc = frappe.get_doc("Leave Application",{"name":leave_id})
        if status not in ("Approved", "Rejected"):
            return response("Invalid Action", 400, None, _("Please choose either Approve or Reject."))
        action = "Approve" if status == "Approved" else "Reject"
        task = get_waiting_leave_task(leave_id, action, workflow_state="Pending Approver")
        if not task:
            return response("Not Waiting For Approval", 409, None,
                            _("This leave application is not waiting for your approval. "
                              "It may already have been actioned. Please refresh and try again."))
        complete_leave_task(task, action)
        doc.reload()
        return response("Success", 201, doc)
    except Exception as e:
        frappe.log_error(message=frappe.get_traceback(), title='Leave Approver Action Error')
        frappe.respond_as_web_page(_("Error"), e , http_status_code=417)
