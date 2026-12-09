# Copyright (c) 2026, ONE FM and contributors
# See license.txt
"""HD Ticket 1967698 / WI-005332: a ToDo cannot be closed while its Task has no type.

Covers the TaskOverride default and the raiser-scoped repair patch.
"""

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.patches.v15_0.set_missing_task_type_for_hd_1967698 import RAISER
from one_fm.patches.v15_0.set_missing_task_type_for_hd_1967698 import execute as repair_task_types

OTHER_USER = "wi005332-other@example.com"


def ensure_task_types():
	for name, routine in (("Routine", 1), ("Action", 0)):
		if not frappe.db.exists("Task Type", name):
			frappe.get_doc({"doctype": "Task Type", "name": name, "is_routine_task": routine}).insert()


def make_untyped_task(subject, auto_repeat=None):
	task = frappe.get_doc({"doctype": "Task", "subject": subject}).insert()
	# The override now fills in a type, so blank it to reproduce the old data.
	frappe.db.set_value("Task", task.name, {"type": None, "is_routine_task": 0, "auto_repeat": auto_repeat}, update_modified=False)
	return task.name


def make_auto_repeat(template):
	auto_repeat = frappe.new_doc("Auto Repeat")
	auto_repeat.update({
		"reference_doctype": "Task",
		"reference_document": template,
		"frequency": "Daily",
		"start_date": frappe.utils.today(),
	})
	auto_repeat.flags.ignore_validate = True
	auto_repeat.flags.ignore_links = True
	auto_repeat.db_insert()
	return auto_repeat.name


def make_todo(task, user, status="Open"):
	todo = frappe.get_doc({
		"doctype": "ToDo",
		"allocated_to": user,
		"reference_type": "Task",
		"reference_name": task,
		"description": "WI-005332 test",
		"status": status,
	})
	todo.flags.ignore_links = True
	todo.db_insert()


class TestTaskDefaultType(FrappeTestCase):
	def setUp(self):
		ensure_task_types()

	def test_a_task_saved_without_a_type_becomes_action(self):
		task = frappe.get_doc({"doctype": "Task", "subject": "WI-005332 one-off"}).insert()
		self.assertEqual(task.type, "Action")
		self.assertEqual(frappe.db.get_value("Task", task.name, "is_routine_task"), 0)

	def test_a_recurring_task_saved_without_a_type_becomes_routine(self):
		task = frappe.get_doc({"doctype": "Task", "subject": "WI-005332 recurring"})
		task.auto_repeat = "AUT-AR-WI005332"
		task.flags.ignore_links = True
		task.insert()
		self.assertEqual(task.type, "Routine")
		self.assertEqual(frappe.db.get_value("Task", task.name, "is_routine_task"), 1)

	def test_a_chosen_type_is_kept(self):
		task = frappe.get_doc({"doctype": "Task", "subject": "WI-005332 typed", "type": "Routine"}).insert()
		self.assertEqual(task.type, "Routine")


class TestRepairTaskTypesPatch(FrappeTestCase):
	def setUp(self):
		ensure_task_types()

		self.template = make_untyped_task("WI-005332 template")
		self.auto_repeat = make_auto_repeat(self.template)
		self.generated = make_untyped_task("WI-005332 generated", auto_repeat=self.auto_repeat)
		self.one_off = make_untyped_task("WI-005332 one-off")
		self.closed_only = make_untyped_task("WI-005332 closed todo")
		self.other_users = make_untyped_task("WI-005332 other user")
		self.already_typed = make_untyped_task("WI-005332 typed")
		# Routine on a one-off: the patch would pick Action if it overwrote.
		frappe.db.set_value("Task", self.already_typed, "type", "Routine", update_modified=False)

		make_todo(self.generated, RAISER)
		make_todo(self.one_off, RAISER)
		make_todo(self.already_typed, RAISER)
		make_todo(self.closed_only, RAISER, status="Closed")
		make_todo(self.other_users, OTHER_USER)

	def type_of(self, task):
		return frappe.db.get_value("Task", task, "type")

	def test_raisers_recurring_task_and_its_template_become_routine(self):
		repair_task_types()
		self.assertEqual(self.type_of(self.generated), "Routine")
		self.assertEqual(self.type_of(self.template), "Routine")
		self.assertEqual(frappe.db.get_value("Task", self.generated, "is_routine_task"), 1)
		self.assertEqual(frappe.db.get_value("Task", self.template, "is_routine_task"), 1)

	def test_raisers_one_off_task_becomes_action(self):
		repair_task_types()
		self.assertEqual(self.type_of(self.one_off), "Action")
		self.assertEqual(frappe.db.get_value("Task", self.one_off, "is_routine_task"), 0)

	def test_tasks_outside_the_raisers_open_todos_are_untouched(self):
		repair_task_types()
		self.assertFalse(self.type_of(self.other_users))
		self.assertFalse(self.type_of(self.closed_only))

	def test_an_existing_type_is_not_overwritten(self):
		repair_task_types()
		self.assertEqual(self.type_of(self.already_typed), "Routine")

	def test_modified_is_not_bumped(self):
		before = frappe.db.get_value("Task", self.generated, "modified")
		repair_task_types()
		self.assertEqual(frappe.db.get_value("Task", self.generated, "modified"), before)
