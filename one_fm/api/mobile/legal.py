import frappe
from frappe.utils import cint
from one_fm.legal.doctype.penalty_issuance.penalty_issuance import (
	get_filtered_employees,
	list_penalty_types,
	list_shifts_with_location,
	append_details,
	insert_and_submit,
)
from frappe import _
import json
from one_fm.utils import response

@frappe.whitelist()
def get_employee_list(shift, penalty_occurence_time):
	try:
		return get_filtered_employees(shift, penalty_occurence_time, as_dict=1)
	except Exception as exc:
		print(frappe.get_traceback())
		frappe.log_error(message=frappe.get_traceback(), title='Get Employee List Error')
		return frappe.utils.response.report_error(exc)


@frappe.whitelist()
def get_penalty_types():
	frappe.has_permission("Penalty Issuance", "create", throw=True)
	try:
		return list_penalty_types()
	except Exception as exc:
		print(frappe.get_traceback())
		frappe.log_error(message=frappe.get_traceback(), title='Get Penalty Types Error')
		return frappe.utils.response.report_error(exc)


@frappe.whitelist()
def get_all_shifts():
	frappe.has_permission("Penalty Issuance", "create", throw=True)
	try:
		return list_shifts_with_location()
	except Exception as exc:
		print(frappe.get_traceback())
		frappe.log_error(message=frappe.get_traceback(), title='Get All Shifts Error')
		return frappe.utils.response.report_error(exc)


@frappe.whitelist()
def issue_penalty(penalty_category, issuing_time, issuing_location, penalty_location, penalty_occurence_time,company_damage, customer_property_damage, asset_damage, other_damages, shift=None, site=None, project=None, site_location=None, penalty_employees=[], penalty_details=[]):
	frappe.has_permission("Penalty Issuance", "create", throw=True)
	try:
		penalty_issuance = frappe.new_doc("Penalty Issuance")
		penalty_issuance.penalty_category = penalty_category
		
		penalty_issuance.issuing_time = issuing_time
		penalty_issuance.location = issuing_location
		penalty_issuance.penalty_location = penalty_location
		penalty_issuance.penalty_occurence_time = penalty_occurence_time

		# The four legacy damage flags are one Third Party Damage check now.
		penalty_issuance.third_party_damage = cint(
			any(cint(flag) for flag in (company_damage, customer_property_damage, asset_damage, other_damages))
		)

		employees = json.loads(penalty_employees)
		for employee in employees:
			penalty_issuance.append('employees', employee)

		penalty_issuance_details = json.loads(penalty_details)
		photos = append_details(penalty_issuance, penalty_issuance_details)

		if penalty_category == "Performance":
			penalty_issuance.shift = shift
			penalty_issuance.site = site
			penalty_issuance.project = project
			penalty_issuance.site_location = site_location


		insert_and_submit(penalty_issuance, photos)
		return penalty_issuance

	except Exception as exc:
		print(frappe.get_traceback())
		frappe.log_error(message=frappe.get_traceback(), title='Penalty Issuance Error')
		return frappe.utils.response.report_error(exc)

	
@frappe.whitelist()
def get_penalties(employee, Role):
	if Role == "Issuance":
		return frappe.get_list("Penalty", filters={"issuer_employee": employee}, fields=["name", "penalty_issuance_time", "workflow_state"], order_by="modified desc")
	else:
		return frappe.get_list("Penalty", filters={"recipient_employee": employee}, fields=["name", "penalty_issuance_time", "workflow_state"], order_by="modified desc")

@frappe.whitelist()
def get_penalty():
	user = frappe.session.user
	user_roles = frappe.get_roles(user)
	if user == "Administrator" or "Legal Manager" in user_roles:
		List = frappe.get_list("Penalty")
	else:
		employee = frappe.get_value("Employee", {"user_id": user}, ["name"])
		if "Penalty Recipient" in user_roles and "Penalty Issuer" in user_roles:
			penalty_issuer = frappe.get_list("Penalty", {"issuer_employee": employee})
			penalty_Recip = frappe.get_list("Penalty", {"recipient_employee": employee})
			penalty_issuer.append(penalty_Recip)
			List = penalty_issuer	
		elif "Penalty Issuer" in user_roles:
			List = frappe.get_list("Penalty", {"issuer_employee": employee})
		else:
			print(employee)
			List = frappe.get_list("Penalty", {"recipient_employee": employee})
	return List

@frappe.whitelist()
def get_penalty_details(penalty_name):
	return frappe.get_doc("Penalty", {"name": penalty_name})

@frappe.whitelist()
def accept_penalty(file, retries, docname):
	"""Penalties are deducted at issuance; the endpoint stays for older app versions."""
	return response("Penalties no longer need to be accepted or rejected.", {}, True, 200)


@frappe.whitelist()
def reject_penalty(rejection_reason, docname):
	"""Penalties are deducted at issuance; the endpoint stays for older app versions."""
	return response("Penalties no longer need to be accepted or rejected.", {}, True, 200)

