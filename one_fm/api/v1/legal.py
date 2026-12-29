from datetime import datetime
from random import choice

import frappe, base64, json, grpc
from frappe.utils import cint, getdate, now
from one_fm.legal.doctype.penalty_issuance.penalty_issuance import (
	get_filtered_employees,
	list_penalty_types,
	list_shifts_with_location,
	submit_through_process,
)
from frappe import _
from one_fm.proto import facial_recognition_pb2_grpc, facial_recognition_pb2
from one_fm.api.v1.utils import response
from one_fm.utils import check_path, create_path


# setup channel for face recognition
face_recognition_service_url = frappe.local.conf.face_recognition_service_url
# options = [('grpc.max_message_length', 100 * 1024 * 1024* 10)]
# channels = [
#     grpc.secure_channel(i, grpc.ssl_channel_credentials(), options=options) for i in face_recognition_service_url
# ]

# setup stub for face recognition
# stubs = [
#     facial_recognition_pb2_grpc.FaceRecognitionServiceStub(i) for i in channels
# ]

stubs = list()


@frappe.whitelist()
def get_employee_list(shift: str = None, penalty_occurence_time: str = None) -> dict:

    if not shift:
        return response("Bad Request", 400, None, "shift required.")

    if not penalty_occurence_time:
        return response("Bad Request", 400, None, "penalty_ocurrence_time required.")

    if not isinstance(shift, str):
        return response("Bad Request", 400, None, "shift must be of type str.")

    if not isinstance(penalty_occurence_time, str):
        return response("Bad Request", 400, None, "penalty_ocurrence_time must be of type str.")

    try:
        result = get_filtered_employees(shift, penalty_occurence_time, as_dict=1)
        return response("Success", 200, result)
    except Exception as error:
        return response("Internal Server Error", 500, None, error)


@frappe.whitelist()
def get_penalty_types():
    """ This method gets the list of penalty types. """
    frappe.has_permission("Penalty Issuance", "create", throw=True)
    try:
        result = list_penalty_types()
        return response("Success", 200, result)
    except Exception as error:
        return response("Internal Server Error", 500, None, error)


@frappe.whitelist()
def get_all_shifts():
    frappe.has_permission("Penalty Issuance", "create", throw=True)
    try:
        result = list_shifts_with_location(active_only=True)

        return response("Success", 200, result)
    except Exception as error:
        return response("Internal Server Error", 500, None, error)


@frappe.whitelist()
def issue_penalty(penalty_category, issuing_location, issuing_time, penalty_location, penalty_occurence_time,company_damage, customer_property_damage, asset_damage, other_damages, shift=None, site=None, project=None, site_location=None, penalty_employees=[], penalty_details=[]):
	try:
		employee, employee_name, designation = frappe.get_value("Employee", {"user_id": frappe.session.user}, ["name","employee_name", "designation"])

		penalty_issuance = frappe.new_doc("Penalty Issuance")
		penalty_issuance.penalty_category = penalty_category
		
		penalty_issuance.issuing_time = issuing_time
		penalty_issuance.location = issuing_location
		penalty_issuance.penalty_location = penalty_location
		penalty_issuance.penalty_occurence_time = penalty_occurence_time

		penalty_issuance.issuing_employee = employee
		penalty_issuance.employee_name = employee_name
		penalty_issuance.designation = designation
		
		# The four legacy damage flags are one Third Party Damage check now.
		penalty_issuance.third_party_damage = cint(
			any(cint(flag) for flag in (company_damage, customer_property_damage, asset_damage, other_damages))
		)
		employees = json.loads(penalty_employees)
		for employee in employees:
			penalty_issuance.append('employees', {'employee_id':employee})

		penalty_issuance_details = json.loads(penalty_details)
		# check and make path for attachments
		path_name = frappe.utils.cstr(frappe.local.site)+"/public/files/Legal"
		if not check_path(path_name):
			create_path(path_name)

		for detail in penalty_issuance_details:
			if detail.get("attachments") and detail.get("attachment_name"):
				filename = detail["attachment_name"]
				attach = detail["attachments"]
				content = base64.b64decode(attach)

				OUTPUT_IMAGE_PATH = path_name+"/"+filename
				fh = open(OUTPUT_IMAGE_PATH, "wb")
				fh.write(content)
				fh.close()
				Attachment_file="/files/Legal/"+filename
				detail.update({'attachments': Attachment_file})

			detail.pop("attachment_name")
			penalty_issuance.append('penalty_issuance_details', detail)

		if penalty_category == "Performance":
			penalty_issuance.shift = shift
			penalty_issuance.site = site
			penalty_issuance.project = project
			penalty_issuance.site_location = site_location


		penalty_issuance.insert()
		submit_through_process(penalty_issuance)
		return response("Success", 201, penalty_issuance)

	except Exception as error:
		frappe.log_error(message=str(error), title='Penalty Issuance Error')
		return response("Internal Server Error", 500, None, error)


@frappe.whitelist()
def get_penalties(employee_id: str = None, role: str = None) -> dict:

	if not employee_id:
		return response("Bad Request", 400, None, "employee_id required.")

	if not isinstance(employee_id, str):
		return response("Bad Request", 400, None, "employee_id must be of type str.")

	if role:
		if not isinstance(role, str):
			return response("Bad Request", 400, None ,"role must be of type str.")
	try:
		employee = frappe.db.get_value("Employee", {"employee_id": employee_id})

		if not employee:
			return response("Resource not found", 404, None, "No employee found with {employee_id}".format(employee_id=employee_id))

		if role and role == "Issuance":
			result = frappe.get_list("Penalty", filters={"issuer_employee": employee}, fields=["name", "penalty_issuance_time", "workflow_state", "recipient_name"], order_by="modified desc")
			if len(result) > 0:
				return response("Success", 200, result)
			else:
				return response("Resource not found", 404, None, "No penalties found for {employee} with role as {role}".format(employee=employee, role=role))
		else:
			result = frappe.get_list("Penalty", filters={"recipient_employee": employee}, fields=["name", "penalty_issuance_time", "workflow_state", "issuer_name"], order_by="modified desc")
			if len(result) > 0:
				return response("Success", 200, result)
			else:
				return response("Resource not found", 404, None, "No penalties found for {employee}".format(employee=employee))
	
	except Exception as error:
		return response("Internal Server Error", 500, None, error)

@frappe.whitelist()
def get_penalty_details(penalty_name: str = None) -> dict:
	"""This method gets the details of a specific penalty provided the name of the penalty document.

	Args:
		penalty_name (str): Name of the penalty document.

	Returns:
		dict: {
            message (str): Brief message indicating the response,
			status_code (int): Status code of response.
            data (dict): Penalty deatils.
            error (str): Any error handled.
		}
	"""
	if not penalty_name:
		return response("Bad Request", 400, None, "penalty_name required.")

	if not isinstance(penalty_name, str):
		return response("Bad Request", 400, None, "penalty_name must be of type str.")

	try:
		penalty_doc = frappe.get_doc("Penalty", {"name": penalty_name})
		if not penalty_doc:
			return response("Resource not found", 404, None, "No penalty of name {penalty_doc} found.".format(penalty_doc=penalty_doc))

		return response("Success", 200, penalty_doc.as_dict())
	
	except Exception as error:
		return response("Internal Server Error", 500, None, error)

@frappe.whitelist()
def accept_penalty(employee_id: str = None, file: str = None, docname: str = None) -> dict:
	"""Penalties are deducted at issuance; the endpoint stays for older app versions."""
	return response("OK", 200, None, "Penalties no longer need to be accepted or rejected.")


@frappe.whitelist()
def reject_penalty(rejection_reason: str = None, docname: str = None):
	"""Penalties are deducted at issuance; the endpoint stays for older app versions."""
	return response("OK", 200, None, "Penalties no longer need to be accepted or rejected.")


@frappe.whitelist()
def get_pending_penalties(employee_id: str = None, role: str = None, is_pending: bool = True) -> dict:
	if not employee_id:
		return response("Bad Request", 400, None, "employee_id required.")

	if not isinstance(employee_id, str):
		return response("Bad Request", 400, None, "employee_id must be of type str.")

	if role:
		if not isinstance(role, str):
			return response("Bad Request", 400, None ,"role must be of type str.")

	filter_param = dict()
	if is_pending:
		filter_param.update({"workflow_state": "Penalty Issued"})


	try:
		employee = frappe.db.get_value("Employee", {"employee_id": employee_id})

		if not employee:
			return response("Resource not found", 404, None, "No employee found with {employee_id}".format(employee_id=employee_id))

		if role and role == "Issuance":
			result = frappe.get_list("Penalty", filters={"issuer_employee": employee, **filter_param}, fields=["name", "penalty_issuance_time", "workflow_state"], order_by="modified desc")
			return response("Success", 200, result)
		result = frappe.get_list("Penalty", filters={"recipient_employee": employee, **filter_param}, fields=["name", "penalty_issuance_time", "workflow_state"], order_by="modified desc")
		return response("Success", 200, result)
			
	except Exception as error:
		frappe.log_error(message=str(error), title="Error while getting penalties (API)")
		return response("Internal Server Error", 500, None, error)


@frappe.whitelist()
def get_subordinates(employee: str = None):
	try:
		if not employee:
			return response("Bad Request", 400, None, "employee is required.")

		if not isinstance(employee, str):
			return response("Bad Request", 400, None, "employee must be of type str.")

		the_subordinates = frappe.db.get_list("Employee", {"reports_to": employee}, ["employee_name", "name"])
		return response("Success", 200, the_subordinates)
	except Exception as e:
		frappe.log_error(message=str(e), title="Error while getting subordinates (API)")
		return response("Internal Server Error", 500, None, e)
        
    
@frappe.whitelist()
def new_issue_penalty(penalty_category, issuing_location, penalty_location, penalty_occurrence_time, company_damage, customer_property_damage, 
                      asset_damage, other_damages, shift=None, site=None, project=None, site_location=None, penalty_employees=[], 
                      penalty_files=[], issuing_time=datetime.strptime(now(), '%Y-%m-%d %H:%M:%S.%f'), penalty_issuance_details=[]):
	try:
		employee, employee_name, designation = frappe.get_value("Employee", {"user_id": frappe.session.user}, ["name","employee_name", "designation"])

		penalty_issuance = frappe.new_doc("Penalty Issuance")
		penalty_issuance.penalty_category = penalty_category.capitalize()
		
		penalty_issuance.issuing_time = issuing_time
		penalty_issuance.location = issuing_location
		penalty_issuance.penalty_location = penalty_location
		penalty_issuance.penalty_occurence_time = penalty_occurrence_time

		penalty_issuance.issuing_employee = employee
		penalty_issuance.employee_name = employee_name
		penalty_issuance.designation = designation
		
		# The four legacy damage flags are one Third Party Damage check now.
		penalty_issuance.third_party_damage = cint(
			any(cint(flag) for flag in (company_damage, customer_property_damage, asset_damage, other_damages))
		)
  
	
		for employee in penalty_employees:
			penalty_issuance.append('employees', {'employee_id':employee})

	
		path_name = frappe.utils.cstr(frappe.local.site)+"/public/files/Legal"
		if not check_path(path_name):
			create_path(path_name)

		for detail in penalty_files:
			if detail.get("attachments") and detail.get("attachment_name"):
				filename = detail["attachment_name"]
				attach = detail["attachments"]
				content = base64.b64decode(attach)

				OUTPUT_IMAGE_PATH = path_name+"/"+filename
				fh = open(OUTPUT_IMAGE_PATH, "wb")
				fh.write(content)
				fh.close()
				Attachment_file="/files/Legal/"+filename
				detail.update({'attachments': Attachment_file})
    

		for obj in penalty_issuance_details:
			penalty_issuance.append('penalty_issuance_details', {"penalty_type": obj})

		if penalty_category == "Performance":
			penalty_issuance.shift = shift
			penalty_issuance.site = site
			penalty_issuance.project = project
			penalty_issuance.site_location = site_location


		penalty_issuance.insert()
		submit_through_process(penalty_issuance)
		return response("Success", 201, penalty_issuance)

	except Exception as error:
		frappe.log_error(message=str(error), title='Penalty Issuance Error')
		return response("Internal Server Error", 500, None, error)


@frappe.whitelist()
def get_shift_employee_list(shift: str = None, penalty_occurrence_time: str = None) -> dict:
    if not shift:
        return response("Bad Request", 400, None, "shift required.")

    if not penalty_occurrence_time:
        return response("Bad Request", 400, None, "penalty_ocurrence_time required.")

    if not isinstance(shift, str):
        return response("Bad Request", 400, None, "shift must be of type str.")

    if not isinstance(penalty_occurrence_time, str):
        return response("Bad Request", 400, None, "penalty_ocurrence_time must be of type str.")

    frappe.has_permission("Penalty Issuance", "create", throw=True)

    try:
        start_date = getdate(penalty_occurrence_time)
    except frappe.ValidationError:
        return response("Bad Request", 400, None, "penalty_ocurrence_time must be a date.")

    try:
        Assignment = frappe.qb.DocType("Shift Assignment")
        Employee = frappe.qb.DocType("Employee")
        result = (
            frappe.qb.from_(Assignment)
            .inner_join(Employee).on(Assignment.employee == Employee.name)
            .select(Assignment.employee.as_("name"), Assignment.employee_name, Employee.designation)
            .where(Assignment.shift == shift)
            .where(Assignment.start_date == start_date)
        ).run(as_dict=True)
        return response("Success", 200, result)
    except Exception as error:
        return response("Internal Server Error", 500, None, error)
    
@frappe.whitelist()
def new_accept_penalty(docname: str = None) -> dict:
	"""Penalties are deducted at issuance; the endpoint stays for older app versions."""
	return response("OK", 200, None, "Penalties no longer need to be accepted or rejected.")

