# Server Script source: "Roster - Unschedule Staff"
#
# Map: Employee Schedule Generator - v1, request_kind "unschedule_staff".
# Run from the Roster page by roster.run_roster_action. This file is the reviewed source of
# the Server Script on the site; test_roster_processa_scripts.py runs it as written.
#
# Namespace the engine provides: frappe, doc, task_data, result, bpmn_id. Nothing is imported.
# The request is task_data["data"]: employees (JSON list of {employee, date}), roster_type,
# start_date, end_date, never_end, selected_days_only. The answer goes in result.
#
# The old endpoint built its DELETE with f-strings from request values. This deletes with
# filters, so every value is bound.
try:
    payload = frappe.parse_json(task_data.get("data") or "{}")
    employees = frappe.parse_json(payload.get("employees") or "[]")
    roster_type = payload.get("roster_type")
    start_date = payload.get("start_date")
    end_date = payload.get("end_date")
    never_end = frappe.utils.cint(payload.get("never_end"))
    selected_days_only = frappe.utils.cint(payload.get("selected_days_only"))

    if not employees:
        frappe.throw("Employees must be selected.")

    if not selected_days_only and not start_date:
        frappe.throw("Must provide a start date if selected days are not targetted")

    employee_list = []
    for row in employees:
        if row["employee"] not in employee_list:
            employee_list.append(row["employee"])

    if start_date:
        employees = [row for row in employees if frappe.utils.getdate(row["date"]) >= frappe.utils.getdate(start_date)]

    if end_date:
        days = frappe.utils.date_diff(end_date, start_date) + 1
        employees = []
        for employee in employee_list:
            for offset in range(days):
                employees.append({"employee": employee, "date": str(frappe.utils.add_days(start_date, offset))})

    # Basic removes Basic and Over-Time schedules; any other type removes only itself.
    if roster_type == "Basic":
        type_filter = ["in", ["Basic", "Over-Time"]]
    else:
        type_filter = roster_type

    if never_end == 1:
        to_delete = []
        for row in employees:
            if row["employee"] not in to_delete:
                to_delete.append(row["employee"])
        if to_delete:
            frappe.db.delete(
                "Employee Schedule",
                {"employee": ["in", to_delete], "date": [">=", start_date], "roster_type": type_filter},
            )
    else:
        for row in employees:
            frappe.db.delete(
                "Employee Schedule",
                {"employee": row["employee"], "date": row["date"], "roster_type": type_filter},
            )

    result["message"] = "Staff(s) unscheduled successfully"
except Exception as e:
    frappe.throw(str(e))
