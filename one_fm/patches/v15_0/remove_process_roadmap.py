"""Drop the Process Roadmap DocType and its child table Meeting Attendee (WI-005661).

Both doctypes are gone from the app. Production held no Process Roadmap records, and nothing
else on the site (maps, workflows, scripts, reports, custom fields, links from other doctypes)
named either doctype; the only reference, the Pathfinder workspace link, is removed from the
workspace JSON in the same change.

Every step checks that the thing exists first, so the patch is safe to run more than once and
on sites that never had the doctypes.
"""

import frappe

# Child table first, then the parent that holds it.
DOCTYPES = ("Meeting Attendee", "Process Roadmap")

# Rows elsewhere that name the doctype and are not removed by dropping its table.
# (doctype holding the row, field that names our doctype)
TRAILS = (
	("Comment", "reference_doctype"),
	("Version", "ref_doctype"),
	("ToDo", "reference_type"),
	("DocShare", "share_doctype"),
	("Custom Field", "dt"),
	("Property Setter", "doc_type"),
	("Custom DocPerm", "parent"),
	("Client Script", "dt"),
	("Workspace Link", "link_to"),
)


def execute():
	for doctype in DOCTYPES:
		remove_doctype(doctype)

	frappe.clear_cache()


def remove_doctype(doctype):
	"""Delete the rows that name the doctype, the DocType row and its table."""
	for trail, field in TRAILS:
		if frappe.db.table_exists(trail):
			frappe.db.delete(trail, {field: doctype})

	if frappe.db.exists("DocType", doctype):
		frappe.delete_doc("DocType", doctype, force=True, ignore_permissions=True)

	# delete_doc removes the DocType row but never the table it described.
	frappe.db.sql_ddl(f"drop table if exists `tab{doctype}`")
