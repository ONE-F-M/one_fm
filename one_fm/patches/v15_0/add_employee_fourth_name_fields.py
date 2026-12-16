from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from one_fm.custom.custom_field.employee import get_employee_custom_fields

FOURTH_NAME_FIELDS = ("one_fm_fourth_name", "one_fm_fourth_name_in_arabic")


def execute():
	"""Create the Employee fourth-name Custom Fields on sites that predate them.

	The fields are defined in custom/custom_field/employee.py, but no patch created
	them on already-installed sites (rename_job_applicant_forth_name only creates the
	Job Applicant ones), so Employee validate failed with
	AttributeError: 'EmployeeOverride' object has no attribute 'one_fm_fourth_name_in_arabic'.

	Only these two fields are created - not the whole Employee list - because tabEmployee
	is close to the InnoDB row limit. Re-running is harmless: existing fields are updated.
	"""
	fields = [f for f in get_employee_custom_fields()["Employee"] if f["fieldname"] in FOURTH_NAME_FIELDS]
	create_custom_fields({"Employee": fields})
