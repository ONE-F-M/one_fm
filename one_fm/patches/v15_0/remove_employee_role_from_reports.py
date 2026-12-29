import frappe

REPORT_ROLES = {
	"Head Hunt Count": ["Employee"],
	"7-Day Consecutive Absences": ["Employee", "Employee Self Service"],
	"Attendance Status per Supervisor": ["Employee"],
	"Justification Report": ["Employee"],
	"Summary Attendance Report": ["Employee"],
	"Issue Type": ["Employee"],
	"Request for Material Report": ["Employee"],
	"Employees Not Using App": ["Employee"],
}


def execute():
	"""A Custom Role record overrides the report's own roles, so clear the roles there too."""
	for report, roles in REPORT_ROLES.items():
		for custom_role in frappe.get_all("Custom Role", {"report": report}, pluck="name"):
			frappe.db.delete(
				"Has Role", {"parenttype": "Custom Role", "parent": custom_role, "role": ["in", roles]}
			)
	frappe.clear_cache()
