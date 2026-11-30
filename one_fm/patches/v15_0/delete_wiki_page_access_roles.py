import frappe


def execute():
	"""Delete the role rows of the removed Wiki Page Access table on ONEFM General Setting."""
	frappe.db.delete(
		"ONEFM Document Access Roles Detail",
		{"parent": "ONEFM General Setting", "parentfield": "wiki_page_access"},
	)
