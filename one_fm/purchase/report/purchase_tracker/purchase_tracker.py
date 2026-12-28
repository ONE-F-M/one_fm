# Copyright (c) 2025, ONE FM and contributors
# For license information, please see license.txt

import frappe
from pypika.functions import Date

def get_data(filters):
    filters = filters or {}
    rfp = frappe.qb.DocType("Request for Purchase")
    item = frappe.qb.DocType("Request for Purchase Quotation Item")
    rfm = frappe.qb.DocType("Request for Material")
    query = (
        frappe.qb.from_(rfp)
        .inner_join(item).on(item.parent == rfp.name)
        .left_join(rfm).on(rfm.name == rfp.request_for_material)
        .select(
            rfp.name.as_("rfp_no"),
            Date(rfp.creation).as_("rfp_date"),
            rfp.type.as_("type"),
            rfp.currency,
            rfp.employee.as_("employee_id"),
            rfp.employee_name.as_("employee_name"),
            rfp.department.as_("department"),
            rfp.project.as_("project"),
            rfm.site.as_("operation_site"),
            rfm.erf.as_("erf_no"),
            item.item_code.as_("item_code"),
            item.qty.as_("qty"),
            item.uom.as_("uom"),
            item.supplier.as_("supplier"),
            (item.rate * item.qty).as_("rfp_amount"),
            item.base_amount.as_("rfp_amount_company_currency"),
        )
        .where(rfp.docstatus == 1)  # only submitted RFP
        .where(item.item_code.isnotnull())
        .orderby(rfp.creation)
    )

    # Date range on creation
    if filters.get("from_date"):
        query = query.where(Date(rfp.creation) >= filters.get("from_date"))
    if filters.get("to_date"):
        query = query.where(Date(rfp.creation) <= filters.get("to_date"))

    for key, column in (
        ("rfp_no", rfp.name),
        ("rfp_type", rfp.type),
        ("project", rfp.project),
        ("site", rfm.site),
        ("employee_id", rfp.employee),
        ("department", rfp.department),
        ("erf_no", rfm.erf),
    ):
        if filters.get(key):
            query = query.where(column == filters.get(key))

    rows = query.run(as_dict=True)

    # Collect RFP/item pairs for Purchase Orders mapping
    if not rows:
        return []

    # Build mapping: (rfp_no, item_code) -> set of PO names
    rfp_nos = {r["rfp_no"] for r in rows}
    # Fetch all relevant PO names and items in one query
    po = frappe.qb.DocType("Purchase Order")
    poi = frappe.qb.DocType("Purchase Order Item")
    po_rows = (
        frappe.qb.from_(po)
        .inner_join(poi).on(poi.parent == po.name)
        .select(po.name.as_("po_name"), poi.item_code, po.one_fm_request_for_purchase.as_("rfp_no"))
        .where(po.docstatus.isin([0, 1]))
        .where(po.one_fm_request_for_purchase.isin(list(rfp_nos)))
    ).run(as_dict=True)
    po_map = {}
    for pr in po_rows:
        if not pr.get("item_code"):
            continue
        key = (pr["rfp_no"], pr["item_code"])
        po_map.setdefault(key, set()).add(pr["po_name"])

    for r in rows:
        key = (r["rfp_no"], r["item_code"])
        r["purchase_order"] = ", ".join(sorted(po_map.get(key, []))) if po_map.get(key) else ""

    return rows

def get_columns(filters=None):
    filters = filters or {}
    rfp_type = (filters.get('rfp_type') or '').strip()

    columns = [
        {"label": "RFP No", "fieldname": "rfp_no", "fieldtype": "Link", "options": "Request for Purchase", "width": 120},
        {"label": "RFP Date", "fieldname": "rfp_date", "fieldtype": "Date", "width": 100},
        {"label": "Type", "fieldname": "type", "fieldtype": "Data", "width": 80},
    ]

    # Conditional Columns
    employee_columns = [
        {"label": "Employee ID", "fieldname": "employee_id", "fieldtype": "Link", "options": "Employee", "width": 110},
        {"label": "Employee Name", "fieldname": "employee_name", "fieldtype": "Data", "width": 140},
        {"label": "Department", "fieldname": "department", "fieldtype": "Link", "options": "Department", "width": 120},
    ]

    project_columns = [
        {"label": "Project", "fieldname": "project", "fieldtype": "Link", "options": "Project", "width": 120},
        {"label": "Operation Site", "fieldname": "operation_site", "fieldtype": "Link", "options": "Operations Site", "width": 140},
    ]

    erf_column = [
        {"label": "ERF No", "fieldname": "erf_no", "fieldtype": "Link", "options": "ERF", "width": 110},
    ]

    if not rfp_type:
        # Show all conditional columns
        columns.extend(employee_columns)
        columns.extend(project_columns)
        columns.extend(erf_column)
    elif rfp_type == 'Project':
        columns.extend(project_columns)
    elif rfp_type in ['Individual', 'Department']:
        columns.extend(employee_columns)
    elif rfp_type == 'Onboarding':
        columns.extend(erf_column)
    # If rfp_type is 'Stock', no extra columns are added.

    tail_columns = [
        {"label": "Item", "fieldname": "item_code", "fieldtype": "Link", "options": "Item", "width": 130},
        {"label": "Quantity", "fieldname": "qty", "fieldtype": "Float", "width": 90},
        {"label": "UoM", "fieldname": "uom", "fieldtype": "Link", "options": "UOM", "width": 70},
        {"label": "Supplier", "fieldname": "supplier", "fieldtype": "Link", "options": "Supplier", "width": 140},
        {"label": "RFP Amount", "fieldname": "rfp_amount", "fieldtype": "Currency", "options": "currency", "width": 110},
        {"label": "RFP Amount (Company Currency)", "fieldname": "rfp_amount_company_currency", "fieldtype": "Currency", "width": 110},
        {"label": "Purchase Order", "fieldname": "purchase_order", "fieldtype": "Data", "width": 160},
        # NOTE: This hidden 'currency' column is required because the 'options' attribute of the 'RFP Amount' column depends on the presence of the 'currency' field.
        {"label": "Currency", "fieldname": "currency", "fieldtype": "Data", "hidden": 1},
    ]

    columns.extend(tail_columns)
    return columns

def execute(filters=None):
    columns = get_columns(filters or {})
    data = get_data(filters or {})
    return columns, data
