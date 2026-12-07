import frappe
import base64
from datetime import date
import datetime
from one_fm.api.v1.utils import check_own_employee, not_own_employee_response, response
from one_fm.api.api import upload_file
from pathlib import Path
import hashlib
import base64, json
from frappe.utils import cint, cstr, getdate

@frappe.whitelist()
def get_user_details(employee_id: str = None):

    if not employee_id:
        return response("Bad Request", 400, None, "employee_id required.")

    if not isinstance(employee_id, str):
        return response("Bad Request", 400, None, "employee_id must be of type str.")

    if not check_own_employee(employee_id):
        return not_own_employee_response()

    try:
        employee = frappe.get_doc("Employee", {"employee_id": employee_id})

        if not employee:
            return response("Resource Not Found", 404, None, "No employee found with {employee_id}".format(employee_id=employee_id))

        user = frappe.get_doc("User", employee.user_id)

        data = {}
        if user:
                data["name"] = user.full_name
                data["email"] =  user.email
                data["phone_number"] = user.mobile_no
                data["user_image"] = user.user_image
        data["designation"] = employee.designation
        data["employee"] = employee.employee_name

        return response("Success", 200, data)

    except Exception as error:
        return response("Internal Server Error", 500, None, error)

@frappe.whitelist()
def change_user_profile_image(employee_id: str = None, image: str = None):

    if not employee_id:
        return response("Bad Request", 400, None, "user_id required.")

    if not isinstance(employee_id, str):
        return response("Bad Request", 400, None, "user_id must be of type str.")

    if not image:
        return response("Bad Request", 400, None, "image required.")

    if not isinstance(image, str):
        return response("Bad Request", 400, None, "image must be of type str.")
    
    content = base64.b64decode(image)
    filename = hashlib.md5((employee_id + str(datetime.datetime.now())).encode('utf-8')).hexdigest() + ".png"
    attachment_path = f"/files/profile_image/{employee_id}/{filename}"

    Path(frappe.utils.cstr(frappe.local.site)+f"/public/files/profile_image/{employee_id}").mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE_PATH = frappe.utils.cstr(frappe.local.site)+f"/public/files/profile_image/{employee_id}/{filename}"
    
    with open(OUTPUT_FILE_PATH, "wb") as fh:
        fh.write(content)

    try:
        employee_user = frappe.db.get_value("Employee", {"employee_id": employee_id}, ["user_id"])

        if not employee_user:
            return response("Resource Not Found", 404, None, "No user found with {employee_id}".format(employee_id=employee_id))

        user = frappe.get_doc("User", employee_user)

        if not user:
            return response("Resource Not Found", 404, None, "No user found with {user_id}".format(user_id = employee_id))

        user_image = upload_file(user, "user_image", filename, attachment_path, content, is_private=False)
        user.user_image = user_image.file_url
        user.save()
        frappe.db.commit()
        
        return response("Success", 201, user.as_dict())
    
    except Exception as error:
        return response("Internal Server Error", 500, None, error)

@frappe.whitelist()
def get_user_roles(employee_id: str = None):
    """This method fetches roles for a given user.

    Args:
        user_id (str): user id (email).

    Returns:
        dict: {
            message (str): Brief message indicating the response,
			status_code (int): Status code of response.
            data (List[str]): List of user roles.
            error (str): Any error handled.
        }
    """
    employee_user = frappe.db.get_value("Employee", {"employee_id": employee_id}, ["user_id"])

    if not employee_user:
        return response("Resource Not Found", 404, None, "No user found with {employee_id}".format(employee_id=employee_id))
    
    user_roles = frappe.get_roles(employee_user)
    
    return response("Success", 200, user_roles)

@frappe.whitelist()
def store_fcm_token(employee_id: str = None , fcm_token: str = None, device_os: str = None):
    if not employee_id:
        return response("Bad Request", 400, None, "employee_id required.")

    if not fcm_token:
        return response("Bad Request", 400, None, "fcm_token required.")

    if not device_os:
        return response("Bad Request", 400, None, "device_os required.")

    if not isinstance(employee_id, str):
        return response("Bad Request", 400, None, "employee_id must be of type str.")
    
    try:
        employee = frappe.get_doc("Employee", {"employee_id": employee_id})
    
        if not employee:
            return response("Resource Not Found", 404, None, "No resource found with {employee_id}".format(employee_id = employee_id))
        
        employee.fcm_token = fcm_token
        employee.device_os = device_os
        employee.save()
        frappe.db.commit()
        return response("Success", 201, employee.as_dict())

    except Exception as error:
        return response("Internal Server Error", 500, None, error)

# The card fields the app is allowed to see. Civil ID is deliberately absent: it is a
# sensitive national identifier and nothing on the Digital Employee ID card needs it.
# If the business ever asks for it, mask it to the last four digits and raise that as
# its own Work Item with sign off (WI-005238).
DIGITAL_EMPLOYEE_ID_FIELDS = (
    "name",
    "employee",
    "employee_id",
    "employee_name",
    "employee_name_in_arabic",
    "designation",
    "designation_in_arabic",
    "date_of_joining",
    "nationality",
    "employee_image_link",
    "qr_code_image_link",
    "status",
    "docstatus",
)


@frappe.whitelist()
def get_digital_employee_id(employee_id: str = None):
    """Return the caller's own Digital Employee ID card for the mobile app Profile section.

    WI-005238. The card data already exists on the Employee ID doctype, including a
    QR code generated at validate time; this only exposes it to the app.

    An employee may hold more than one Employee ID record over time (reissued after
    Damaged, Expired or Changed), so the newest issued record wins, and an employee
    with only an unissued request still gets a card marked is_issued=False rather
    than an empty screen.
    """

    # No isinstance check here, unlike the older endpoints in this module: the
    # employee_id annotation above means frappe.whitelist's typing validation rejects a
    # non-string before the body runs, so such a branch could never be reached.
    if not employee_id:
        return response("Bad Request", 400, None, "employee_id required.")

    if not check_own_employee(employee_id):
        return not_own_employee_response()

    try:
        employee = frappe.db.get_value(
            "Employee", {"employee_id": employee_id}, ["name", "employee_name"], as_dict=True
        )

        if not employee:
            return response(
                "Resource Not Found", 404, None,
                "No employee found with {employee_id}".format(employee_id=employee_id)
            )

        # check_own_employee above has already established that this is the caller's own
        # record, so the read is deliberately not filtered again by user permissions:
        # an employee is not granted read on the Employee ID doctype itself, and
        # frappe.get_list would hand back an empty card to its rightful owner.
        records = frappe.get_all(
            "Employee ID",
            filters={"employee": employee.name, "docstatus": ["!=", 2]},
            fields=list(DIGITAL_EMPLOYEE_ID_FIELDS),
            order_by="docstatus desc, creation desc",
            limit_page_length=1,
        )

        if not records:
            return response(
                "Resource Not Found", 404, None,
                "No Employee ID record found for {employee_id}".format(employee_id=employee_id)
            )

        card = records[0]
        # Submitted means the card has actually been issued; anything still in the
        # request workflow is shown to the employee but flagged as not yet issued.
        card["is_issued"] = cint(card.pop("docstatus")) == 1

        return response("Success", 200, card)

    except Exception as error:
        frappe.log_error(
            title="get_digital_employee_id failed",
            message=frappe.get_traceback(),
        )
        return response("Internal Server Error", 500, None, error)
