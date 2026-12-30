# Copyright (c) 2024, ONE FM and contributors
# For license information, please see license.txt

import frappe

def execute(filters=None):
    columns, data = [], []

    columns = [
        {"fieldname": "name", "label": "Ticket ID", "fieldtype": "Link", "options": "HD Ticket", "width": 100},
        {"fieldname": "subject", "label": "Subject", "fieldtype": "Data", "width": 200},
        {"fieldname": "planning_prompts_count", "label": "Planning Prompts Count", "fieldtype": "Int", "width": 150},
        {"fieldname": "execution_prompt_count", "label": "Execution Prompt Count", "fieldtype": "Int", "width": 150},
        {"fieldname": "custom_bug_buster", "label": "Bug Buster", "fieldtype": "Link", "options": "User", "width": 150},
        {"fieldname": "resolution_details", "label": "Resolution", "fieldtype": "Small Text", "width": 300},
    ]

    Ticket = frappe.qb.DocType("HD Ticket")
    query = (
        frappe.qb.from_(Ticket)
        .select(
            Ticket.name, Ticket.subject, Ticket.planning_prompts_count, Ticket.execution_prompt_count,
            Ticket.custom_bug_buster, Ticket.resolution_details,
        )
        .where(Ticket.ticket_type == "Bug")
    )
    if filters.get("from_date") and filters.get("to_date"):
        query = query.where(Ticket.creation[filters.get("from_date"):filters.get("to_date")])
    data = query.run(as_dict=True)

    return columns, data
