import frappe


def revoke_and_delete_existing_tokens(doc, event):
    """
        Marks every other Active token of the same client and user as Revoked, in the
        same request and with one query.
    """
    frappe.db.set_value(
        "OAuth Bearer Token",
        {"client": doc.client, "user": doc.user, "status": "Active", "name": ["!=", doc.name]},
        "status",
        "Revoked",
    )
