import frappe

WIKI_DOCTYPES = (
	"Migrate To Wiki",
	"Wiki Group Item",
	"Wiki Page",
	"Wiki Page Patch",
	"Wiki Page Revision",
	"Wiki Page Revision Item",
	"Wiki Settings",
	"Wiki Sidebar",
	"Wiki Space",
)
WIKI_ROLES = ("Wiki Approver", "Wiki Editor", "Wiki Manager")
ROLE_TABLES = ("Has Role", "DocPerm", "Custom DocPerm", "ONEFM Document Access Roles Detail")


def execute():
	"""Delete what uninstalling the Wiki app leaves on a site: custom fields, property setters, files and roles."""
	frappe.db.delete("Custom Field", {"dt": ("in", WIKI_DOCTYPES)})
	frappe.db.delete("Property Setter", {"doc_type": ("in", WIKI_DOCTYPES)})
	for file_name in frappe.get_all("File", filters={"attached_to_doctype": ("in", WIKI_DOCTYPES)}, pluck="name"):
		frappe.delete_doc("File", file_name, force=True)
	for table in ROLE_TABLES:
		frappe.db.delete(table, {"role": ("in", WIKI_ROLES)})
	for role in WIKI_ROLES:
		frappe.delete_doc_if_exists("Role", role, force=True)
