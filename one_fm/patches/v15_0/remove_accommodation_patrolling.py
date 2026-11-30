"""Drop Accommodation Patrolling and Accommodation Patrolling Checklist, and everything on
the site that was built on them.

The doctypes and their controllers are gone from the app, so a migrate would otherwise
leave the DocType rows, the tables, the per-date ACC-PATROL-<date> number series and the
Processa maps that start on Accommodation Patrolling behind.

Order matters. The Processa maps and their runs go first, then the config records that
name each doctype, then the doctype itself (child table before parent), then its table.

This DELETES the Accommodation Patrolling records themselves, together with their ToDos,
comments, versions and the Processa runs. It cannot be reversed from here - restore from
a backup if the doctypes are ever wanted back.

Every step checks that the thing exists first, so the patch is safe to run more than once
and on sites that never had a given record (or never had Processa).
"""

import frappe

PARENT = "Accommodation Patrolling"
CHILD = "Accommodation Patrolling Checklist"

# Child table first, then the parent that holds it.
DOCTYPES = (CHILD, PARENT)

# Process is a tree and "Accommodation Patrolling" is the group of the other two: the
# children go first, or the group's delete is refused.
PROCESS_NAMES = (
	"Accommodation Patrolling Lifecycle",
	"Accommodation Patrolling Creation",
	"Accommodation Patrolling",
)

SERIES_PREFIX = "ACC-PATROL-"

# Rows elsewhere that name the doctype and are not removed by dropping its table.
# (doctype holding the row, field that names our doctype)
TRAILS = (
	("Workflow Action", "reference_doctype"),
	("Comment", "reference_doctype"),
	("Version", "ref_doctype"),
	("ToDo", "reference_type"),
	("Custom Field", "dt"),
	("Property Setter", "doc_type"),
	("Custom DocPerm", "parent"),
	("Client Script", "dt"),
	("Server Script", "reference_doctype"),
	("DocShare", "share_doctype"),
	("Workspace Link", "link_to"),
)


def execute():
	remove_processa_records()

	for doctype in DOCTYPES:
		remove_doctype(doctype)

	remove_series()
	frappe.clear_cache()


def remove_processa_records():
	"""Delete the maps that start on Accommodation Patrolling, their runs and the Process records."""
	if frappe.db.table_exists("BPMN Process Model"):
		models = set(
			frappe.get_all(
				"BPMN Process Model", filters={"process_name": ["in", PROCESS_NAMES]}, pluck="name"
			)
		)
		if frappe.db.table_exists("BPMN Start Event Config"):
			models.update(
				frappe.get_all(
					"BPMN Start Event Config",
					filters={"trigger_doctype": PARENT, "parenttype": "BPMN Process Model"},
					pluck="parent",
				)
			)

		# Runs first: an instance points at its model through process_model.
		if frappe.db.table_exists("BPMN Process Instance"):
			instances = set(
				frappe.get_all(
					"BPMN Process Instance", filters={"context_doctype": PARENT}, pluck="name"
				)
			)
			if models:
				instances.update(
					frappe.get_all(
						"BPMN Process Instance",
						filters={"process_model": ["in", list(models)]},
						pluck="name",
					)
				)
			for name in instances:
				_delete("BPMN Process Instance", name)

		for name in models:
			_delete("BPMN Process Model", name)

	if frappe.db.table_exists("Process"):
		for name in PROCESS_NAMES:
			_delete("Process", name)


def remove_doctype(doctype):
	"""Delete the config that names the doctype, its records, the DocType row and its table."""
	if frappe.db.table_exists("Workflow"):
		for name in frappe.get_all("Workflow", filters={"document_type": doctype}, pluck="name"):
			_delete("Workflow", name)

	for trail, field in TRAILS:
		if frappe.db.table_exists(trail):
			frappe.db.delete(trail, {field: doctype})

	# The records themselves, before the table goes.
	if frappe.db.table_exists(doctype):
		frappe.db.delete(doctype)

	if frappe.db.exists("DocType", doctype):
		frappe.delete_doc("DocType", doctype, force=True, ignore_permissions=True)

	# delete_doc removes the DocType row but never the table it described.
	frappe.db.sql_ddl(f"drop table if exists `tab{doctype}`")


def remove_series():
	"""Delete the per-date ACC-PATROL-<date> counters the controller created."""
	Series = frappe.qb.DocType("Series")
	frappe.qb.from_(Series).delete().where(Series.name.like(f"{SERIES_PREFIX}%")).run()


def _delete(doctype, name):
	if frappe.db.exists(doctype, name):
		frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
