import frappe

# The mobile Home tile for Shift Permission. Only shift-working employees see it:
# see SHIFT_WORKING_ONLY_SERVICES in one_fm.api.v1.configuration.
GROUP = "Shifts"
GROUP_ICON = "calendar-range"

SERVICE = "Shift Permission"
SERVICE_ICON = "clock-outline"
SERVICE_AR = "إذن المناوبة"


def execute():
	frappe.reload_doc("one_fm", "doctype", "app_service_group")
	frappe.reload_doc("one_fm", "doctype", "app_service")

	if not frappe.db.exists("App Service Group", GROUP):
		frappe.get_doc(
			{"doctype": "App Service Group", "group_name": GROUP, "icon": GROUP_ICON, "status": "Active"}
		).insert(ignore_permissions=True)

	values = {
		"service_group": GROUP,
		"icon": SERVICE_ICON,
		"status": "Active",
		# Auto-assigned so shift workers get the tile on Home without adding it themselves.
		"auto_assign": 1,
		"assign_to_timesheet_employees": 1,
		"assign_to_non_timesheet_employees": 1,
	}
	if frappe.db.exists("App Service", SERVICE):
		frappe.db.set_value("App Service", SERVICE, values)
	else:
		frappe.get_doc({"doctype": "App Service", "service": SERVICE, **values}).insert(ignore_permissions=True)

	if not frappe.db.exists("Translation", {"source_text": SERVICE, "language": "ar"}):
		frappe.get_doc(
			{"doctype": "Translation", "language": "ar", "source_text": SERVICE, "translated_text": SERVICE_AR}
		).insert(ignore_permissions=True)

	service = frappe.db.get_value("App Service", SERVICE, ["status", "service_group"], as_dict=True)
	if service.status != "Active" or service.service_group != GROUP:
		frappe.throw(f"{SERVICE} App Service was not set up: {service}")
