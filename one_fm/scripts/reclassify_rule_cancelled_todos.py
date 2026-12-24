"""
One-off correction: give every finished ToDo the status its own history supports.

DocType: ToDo. Field changed: status (Closed <-> Cancelled only). A Version row is
added for every ToDo touched so its timeline shows the correction.

Why
	1. Assignment rules released an approver's ToDo as Cancelled even when the
	   approver actioned the record (fixed going forward in the assignment rule
	   override). Those ToDos should be Closed.
	2. The old Google Task sync wrote status straight to the database, flipping
	   Cancelled ToDos to Closed (and a few the other way) with nothing in the
	   timeline, so the form shows "changed status to Cancelled" on a Closed ToDo.

Rule, for each ToDo whose status is Closed or Cancelled
	- Read the last status change in the ToDo's own Version history.
	- If that change was to Cancelled and the assignee was the user saving, they
	  actioned the record and the correct status is Closed when either
	    the ToDo came from an assignment rule (the rule released it on their save), or
	    the same user saved the referenced document within ACTION_WINDOW_SECONDS
	    (code that clears assignments on approval, without a rule).
	  A ToDo the assignee cancelled by hand, with no matching save on the document,
	  stays Cancelled.
	- Otherwise the correct status is the one the history recorded.
	- ToDos with no recorded status change, or whose history ends in Open, are left
	  alone: other code (for example the Task override) legitimately writes those.
	Version rows store the status as shown to the user, so translated or older
	spellings ("Canceled", Arabic labels) are normalised first.

Running it
	Dry run (default, changes nothing, prints counts):
		bench execute one_fm.scripts.reclassify_rule_cancelled_todos.execute
	Apply:
		bench execute one_fm.scripts.reclassify_rule_cancelled_todos.execute --kwargs "{'apply': True}"
	Only some ToDos:
		bench execute one_fm.scripts.reclassify_rule_cancelled_todos.execute --kwargs "{'todos': ['nqdbeojm8e']}"

	Pages through ToDos by name and commits after each page when applying. Uses
	update_modified=False and never saves the ToDo, so no hooks, Processa maps or
	Google calls run. A second run finds nothing to change.
"""

import json
from collections import Counter

import frappe
from frappe.utils import add_to_date, cint

TERMINAL = ("Closed", "Cancelled")
ACTION_WINDOW_SECONDS = 10

STATUS_SPELLINGS = {
	"open": "Open",
	"مفتوح": "Open",
	"مفتوحة": "Open",
	"closed": "Closed",
	"مغلق": "Closed",
	"مغلقة": "Closed",
	"cancelled": "Cancelled",
	"canceled": "Cancelled",
	"cancelado": "Cancelled",
	"ألغيت": "Cancelled",
	"ملغى": "Cancelled",
	"ملغي": "Cancelled",
	"ملغاة": "Cancelled",
}


def normalise_status(value):
	return STATUS_SPELLINGS.get((value or "").strip().lower())


def last_status_change(versions):
	"""
	Return (version, status) of the newest status change in a ToDo's Version rows,
	given newest first. Status is normalised; None when it cannot be read.
	"""
	for version in versions:
		try:
			changed = json.loads(version.data or "{}").get("changed") or []
		except ValueError:
			continue
		for change in changed:
			if change and change[0] == "status" and len(change) >= 3:
				return version, normalise_status(change[2])
	return None, None


def saved_reference_at(todo, user, when):
	"""True if `user` saved the ToDo's referenced document around `when`."""
	if not (todo.reference_type and todo.reference_name):
		return False
	return bool(
		frappe.db.exists(
			"Version",
			{
				"ref_doctype": todo.reference_type,
				"docname": todo.reference_name,
				"owner": user,
				"creation": [
					"between",
					[add_to_date(when, seconds=-ACTION_WINDOW_SECONDS), add_to_date(when, seconds=ACTION_WINDOW_SECONDS)],
				],
			},
		)
	)


def correct_status(todo, version, recorded):
	"""The status this ToDo should carry, or None to leave it alone."""
	if recorded not in TERMINAL:
		return None
	# Administrator is excluded: this script's own timeline entries are written
	# as Administrator, and a release by a scheduler is not an assignee action.
	actor = version.owner
	if recorded == "Cancelled" and actor == todo.allocated_to and actor != "Administrator":
		if todo.assignment_rule or saved_reference_at(todo, actor, version.creation):
			return "Closed"
	return recorded


def add_timeline_entry(todo_name, old_status, new_status):
	frappe.get_doc(
		{
			"doctype": "Version",
			"ref_doctype": "ToDo",
			"docname": todo_name,
			"data": frappe.as_json(
				{"changed": [["status", old_status, new_status]], "added": [], "removed": [], "row_changed": []}
			),
		}
	).insert(ignore_permissions=True)


def get_versions(names):
	rows = frappe.get_all(
		"Version",
		filters={"ref_doctype": "ToDo", "docname": ["in", names]},
		fields=["docname", "owner", "data", "creation"],
		order_by="creation desc",
	)
	by_todo = {}
	for row in rows:
		by_todo.setdefault(row.docname, []).append(row)
	return by_todo


def execute(apply=False, todos=None, page_size=500, limit=None, verbose=False):
	apply = bool(cint(apply))
	page_size = cint(page_size) or 500
	limit = cint(limit)
	if todos:
		todos = frappe.parse_json(todos) if isinstance(todos, str) else list(todos)
		page_size = len(todos)

	counts = Counter()
	examples = {}
	last_name = ""
	seen = 0

	while True:
		filters = {"status": ["in", TERMINAL], "name": [">", last_name]}
		if todos:
			filters["name"] = ["in", todos]
		page = frappe.get_all(
			"ToDo",
			filters=filters,
			fields=["name", "status", "allocated_to", "assignment_rule", "reference_type", "reference_name"],
			order_by="name asc",
			limit=page_size,
		)
		if not page:
			break

		versions = get_versions([todo.name for todo in page])
		for todo in page:
			seen += 1
			version, recorded = last_status_change(versions.get(todo.name, []))
			if not version:
				counts["no recorded status change"] += 1
				continue
			target = correct_status(todo, version, recorded)
			if target is None:
				counts["history not Closed or Cancelled, left alone"] += 1
				continue
			if target == todo.status and recorded == todo.status:
				counts["already correct"] += 1
				continue

			if target != todo.status:
				key = f"{todo.status} -> {target}"
			else:
				key = f"{todo.status} kept, timeline entry added"
			counts[key] += 1
			examples.setdefault(key, [])
			if len(examples[key]) < 5:
				examples[key].append(todo.name)
			if verbose:
				print(todo.name, key, "(history:", recorded, "by", version.owner + ")")

			if apply:
				if target != todo.status:
					frappe.db.set_value("ToDo", todo.name, "status", target, update_modified=False)
				add_timeline_entry(todo.name, recorded if target == todo.status else todo.status, target)

		if apply:
			frappe.db.commit()

		if todos or (limit and seen >= limit):
			break
		last_name = page[-1].name

	summary = {"apply": apply, "checked": seen, "counts": dict(counts), "examples": examples}
	print(json.dumps(summary, indent=1, ensure_ascii=False))
	return summary
