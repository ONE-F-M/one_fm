def get_appraisal_custom_fields():
    """Fields the Appraisal Lifecycle process writes (WI-005266). All are read only."""
    return {
        "Appraisal": [
            {
                "fieldname": "workflow_state",
                "fieldtype": "Link",
                "insert_after": "status",
                "label": "Workflow State",
                "options": "Workflow State",
                "read_only": 1,
                "allow_on_submit": 1,
                "no_copy": 1
            },
            {
                "fieldname": "site_supervisor",
                "fieldtype": "Link",
                "insert_after": "designation",
                "label": "Site Supervisor",
                "options": "Employee",
                "read_only": 1
            },
            {
                "fieldname": "site_supervisor_user",
                "fieldtype": "Link",
                "insert_after": "site_supervisor",
                "label": "Site Supervisor User",
                "options": "User",
                "read_only": 1
            },
            {
                "fieldname": "attendance_and_discipline_section",
                "fieldtype": "Section Break",
                "insert_after": "final_score",
                "label": "Attendance and Discipline"
            },
            {
                "fieldname": "present_days",
                "fieldtype": "Int",
                "insert_after": "attendance_and_discipline_section",
                "label": "Present Days",
                "read_only": 1
            },
            {
                "fieldname": "absent_unexcused_days",
                "fieldtype": "Int",
                "insert_after": "present_days",
                "label": "Absent Unexcused Days",
                "read_only": 1
            },
            {
                "fieldname": "day_off_overtime",
                "fieldtype": "Float",
                "insert_after": "absent_unexcused_days",
                "label": "Day Off Overtime",
                "read_only": 1
            },
            {
                "fieldname": "total_overtime_hours",
                "fieldtype": "Float",
                "insert_after": "day_off_overtime",
                "label": "Total Overtime Hours",
                "read_only": 1
            },
            {
                "fieldname": "number_of_penalties",
                "fieldtype": "Int",
                "insert_after": "total_overtime_hours",
                "label": "Number of Penalties",
                "read_only": 1
            },
            {
                "fieldname": "penalty_type",
                "fieldtype": "Small Text",
                "insert_after": "number_of_penalties",
                "label": "Penalty Type",
                "read_only": 1
            },
            {
                "fieldname": "total_damage_amount",
                "fieldtype": "Currency",
                "insert_after": "penalty_type",
                "label": "Total Damage Amount",
                "read_only": 1
            }
        ]
    }
