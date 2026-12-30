"""WI-006051: remove the hidden "Signature" field from Employee.

The field is empty on every Employee and nothing writes to it. Its only readers were the
get_signatures methods of Purchase Request and Supplier Purchase Order (0 records each),
which are removed in the same change. "Employee Signature" (employee_signature) is a
different field, removed separately by remove_employee_signature_field.

The "Supplier Purchase Order PF" print format is stored in the database (Print Format is not
a synced fixture) and calls doc.get_signatures(...). Frappe's Jinja raises on a call to a
method that no longer exists, so the call is stripped from every Print Format that has it.
It only ever showed an image when the empty field held one, so the printed page does not
change.

delete_doc runs the Custom Field's on_trash, which also clears any Property Setter on the
field. The tabEmployee column is left in place.
"""

import re

import frappe

CUSTOM_FIELD = "Employee-signature"

# {%if doc.get_signatures(doc.requested_by)%}<img src="{{doc.get_signatures(...)}}" ... />{%endif%}
SIGNATURE_BLOCK = re.compile(
	r"[ \t]*\{%-?\s*if\s+doc\.get_signatures\([^)]*\)\s*-?%\}.*?\{%-?\s*endif\s*-?%\}[ \t]*\n?",
	re.S,
)


def strip_signature_block(html: str) -> str:
	return SIGNATURE_BLOCK.sub("", html or "")


def execute():
	for print_format in frappe.get_all(
		"Print Format", filters={"html": ["like", "%get_signatures%"]}, fields=["name", "html"]
	):
		html = strip_signature_block(print_format.html)
		if html != print_format.html:
			frappe.db.set_value("Print Format", print_format.name, "html", html, update_modified=False)

	if frappe.db.exists("Custom Field", CUSTOM_FIELD):
		frappe.delete_doc("Custom Field", CUSTOM_FIELD, ignore_permissions=True)

	frappe.clear_cache(doctype="Employee")
