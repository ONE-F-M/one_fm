import frappe
from frappe.permissions import add_permission, update_permission_property


def execute():
	"""Move the roles of the removed Wiki Page Access table to Custom DocPerm, then delete its rows."""
	filters = {"parent": "ONEFM General Setting", "parentfield": "wiki_page_access"}
	roles = set(frappe.get_all("ONEFM Document Access Roles Detail", filters=filters, pluck="role"))
	for doctype in ("Wiki Page", "Wiki Page Patch"):
		if not frappe.db.exists("DocType", doctype):
			continue
		for role in roles:
			add_permission(doctype, role)
			for ptype in ("read", "write", "create"):
				update_permission_property(doctype, role, 0, ptype, 1)
	frappe.db.delete("ONEFM Document Access Roles Detail", filters)
