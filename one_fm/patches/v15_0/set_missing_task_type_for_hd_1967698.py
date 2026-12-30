"""HD Ticket 1967698 / WI-005332.

The ToDo Lifecycle Server Script refuses to close a ToDo whose Task has no type.
The raiser's daily and weekly Tasks come from Auto Repeat templates that were
created without a type, so every generated Task inherits the blank and none of
her ToDos can be closed.

Scope is limited to the raiser: the Tasks behind her open ToDos, plus the Auto
Repeat templates those Tasks were generated from (so tomorrow's Tasks carry a
type too). Recurring Tasks and templates become Routine; anything else Action.

The value is written with db.set_value so the Task controller does not run:
a save would re-sync assignments, cancel ToDos on Pending Review Tasks and fire
the Task lifecycle process map.
"""

import frappe

RAISER = "j.haider@one-fm.com"
RECURRING_TYPE = "Routine"
ONE_OFF_TYPE = "Action"


def execute():
	if not (frappe.db.exists("Task Type", RECURRING_TYPE) and frappe.db.exists("Task Type", ONE_OFF_TYPE)):
		return

	task_names = set(
		frappe.get_all(
			"ToDo",
			filters={"allocated_to": RAISER, "status": "Open", "reference_type": "Task"},
			pluck="reference_name",
		)
	)
	if not task_names:
		return

	tasks = frappe.get_all(
		"Task",
		filters={"name": ["in", list(task_names)]},
		fields=["name", "type", "auto_repeat"],
	)

	auto_repeats = {t.auto_repeat for t in tasks if t.auto_repeat}
	templates = set()
	if auto_repeats:
		templates = set(
			frappe.get_all(
				"Auto Repeat",
				filters={"name": ["in", list(auto_repeats)], "reference_doctype": "Task"},
				pluck="reference_document",
			)
		)
		tasks += frappe.get_all(
			"Task",
			filters={"name": ["in", list(templates - task_names)]},
			fields=["name", "type", "auto_repeat"],
		)

	routine, action = [], []
	for task in tasks:
		if task.type:
			continue
		if task.auto_repeat or task.name in templates:
			routine.append(task.name)
		else:
			action.append(task.name)

	for task_type, names in ((RECURRING_TYPE, routine), (ONE_OFF_TYPE, action)):
		if names:
			# Task.is_routine_task is fetched from the Task Type on save; set it
			# too so these rows match Tasks that were saved with the type.
			frappe.db.set_value(
				"Task",
				{"name": ["in", names]},
				{
					"type": task_type,
					"is_routine_task": frappe.db.get_value("Task Type", task_type, "is_routine_task"),
				},
				update_modified=False,
			)
