import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.model.rename_doc import get_link_fields

# Frappe's DocType rename runs UPDATE ... WHERE <column> = <old name> on every Link-to-DocType column.
# On a large table without an index that is a full scan inside one transaction, which collides with live writes.
MIN_ROWS = 100000


def execute():
	for link in get_link_fields("DocType"):
		parent, fieldname = link["parent"], link["fieldname"]
		if link["issingle"] or frappe.db.estimate_count(parent) < MIN_ROWS:
			continue
		if has_leading_index(parent, fieldname):
			continue
		add_index(parent, fieldname)


def has_leading_index(doctype: str, fieldname: str) -> bool:
	"""An index whose first column is this one, which is what an equality UPDATE can use."""
	statistics = frappe.qb.Schema("information_schema").statistics
	return bool(
		frappe.qb.from_(statistics)
		.select(statistics.column_name)
		.where(statistics.table_schema == frappe.conf.db_name)
		.where(statistics.table_name == "tab" + doctype)
		.where(statistics.seq_in_index == 1)
		.where(statistics.column_name == fieldname)
		.run()
	)


def add_index(doctype: str, fieldname: str) -> None:
	custom_field = frappe.db.get_value("Custom Field", {"dt": doctype, "fieldname": fieldname})
	if custom_field:
		field = frappe.get_doc("Custom Field", custom_field)
		field.search_index = 1
		field.save(ignore_permissions=True)  # patch: saving the field adds the index to the table
		return
	make_property_setter(doctype, fieldname, "search_index", 1, "Check")
	frappe.clear_cache(doctype=doctype)
	frappe.db.updatedb(doctype)
