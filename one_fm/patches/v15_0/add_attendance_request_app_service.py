import frappe

# The mobile tile for raising an Attendance Request (Work From Home or On Duty).
#
# The app builds its sections from App Service records, and opens the route keyed on the
# service name in its serviceRouteMap, so the name here and the app entry must match.
GROUP = "Attendance"
GROUP_ICON = "clock-outline"

SERVICE = "Attendance Request"
SERVICE_ICON = "calendar-check"  # must exist in the app's MdiIcon iconMap


def execute():
	frappe.reload_doc("one_fm", "doctype", "app_service_group")
	frappe.reload_doc("one_fm", "doctype", "app_service")

	if not frappe.db.exists("App Service Group", GROUP):
		frappe.get_doc({
			"doctype": "App Service Group",
			"group_name": GROUP,
			"icon": GROUP_ICON,
			"status": "Active",
		}).insert(ignore_permissions=True)

	if not frappe.db.exists("App Service", SERVICE):
		frappe.get_doc({
			"doctype": "App Service",
			"service": SERVICE,
			"service_group": GROUP,
			"icon": SERVICE_ICON,
			"status": "Active",
			# Any employee can work from home or be on duty off site.
			"assign_to_timesheet_employees": 1,
			"assign_to_non_timesheet_employees": 1,
		}).insert(ignore_permissions=True)

	service = frappe.db.get_value("App Service", SERVICE, ["status", "service_group"], as_dict=True)
	if not service or service.status != "Active" or service.service_group != GROUP:
		frappe.throw(f"{SERVICE} App Service was not set up: {service}")
