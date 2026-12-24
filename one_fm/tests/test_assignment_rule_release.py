from unittest.mock import patch

import frappe
from frappe.cache_manager import clear_doctype_map
from frappe.tests.utils import FrappeTestCase

TEST_DOCTYPE = "Note"
USER_STAGE_ONE = "release-stage-one@example.com"
USER_STAGE_TWO = "release-stage-two@example.com"
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def make_user(email):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	# Assignees can write their records on production; sharing to the next stage needs it.
	frappe.get_doc("User", email).add_roles("System Manager")


def make_rule(name, user, assign_condition, unassign_condition, priority, close_condition=None):
	return frappe.get_doc(
		{
			"doctype": "Assignment Rule",
			"name": name,
			"document_type": TEST_DOCTYPE,
			"description": "Release test",
			"priority": priority,
			"rule": "Round Robin",
			"assign_condition": assign_condition,
			"unassign_condition": unassign_condition,
			"close_condition": close_condition,
			"users": [{"user": user}],
			"assignment_days": [{"day": day} for day in DAYS],
		}
	).insert(ignore_permissions=True)


def todo_status(note, user):
	return frappe.get_all(
		"ToDo",
		filters={"reference_type": TEST_DOCTYPE, "reference_name": note.name, "allocated_to": user},
		pluck="status",
		order_by="creation asc",
	)


class TestAssignmentRuleRelease(FrappeTestCase):
	"""
	Two stages, like a Timesheet: stage one (the submitter) while notify_on_login is 0,
	stage two (the approver) once it is 1. Neither rule has a close condition, which is
	how the Timesheet rules are set up on production.
	"""

	def setUp(self):
		frappe.set_user("Administrator")
		self.enqueue = patch("frappe.enqueue")
		self.enqueue.start()
		# Keep the rules on this test's own document type only.
		frappe.db.set_value("Assignment Rule", {"document_type": TEST_DOCTYPE}, "disabled", 1)
		make_user(USER_STAGE_ONE)
		make_user(USER_STAGE_TWO)
		self.stage_one = make_rule(
			"_Test Release Stage One",
			USER_STAGE_ONE,
			"public == 1 and notify_on_login == 0",
			"notify_on_login == 1",
			priority=1,
		)
		self.stage_two = make_rule(
			"_Test Release Stage Two",
			USER_STAGE_TWO,
			"public == 1 and notify_on_login == 1",
			"public == 0 or notify_on_login == 0",
			priority=0,
		)
		clear_doctype_map("Assignment Rule", TEST_DOCTYPE)

	def tearDown(self):
		self.enqueue.stop()
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def make_note(self):
		note = frappe.get_doc(
			{"doctype": TEST_DOCTYPE, "title": "_Test Release " + frappe.generate_hash(length=6), "public": 1}
		).insert(ignore_permissions=True)
		self.assertEqual(todo_status(note, USER_STAGE_ONE), ["Open"])
		return note

	def save_as(self, user, note, **values):
		frappe.set_user(user)
		note.reload()
		note.update(values)
		note.save(ignore_permissions=True)
		frappe.set_user("Administrator")

	def test_assignee_action_closes_their_todo(self):
		note = self.make_note()
		self.save_as(USER_STAGE_ONE, note, notify_on_login=1)

		self.assertEqual(todo_status(note, USER_STAGE_ONE), ["Closed"])
		self.assertEqual(todo_status(note, USER_STAGE_TWO), ["Open"])

		self.save_as(USER_STAGE_TWO, note, public=0)
		self.assertEqual(todo_status(note, USER_STAGE_TWO), ["Closed"])

	def test_record_moved_by_someone_else_cancels_the_todo(self):
		note = self.make_note()
		self.save_as("Administrator", note, notify_on_login=1)

		self.assertEqual(todo_status(note, USER_STAGE_ONE), ["Cancelled"])
		self.assertEqual(todo_status(note, USER_STAGE_TWO), ["Open"])

	def test_closed_todo_not_reopened_on_next_save(self):
		note = self.make_note()
		self.save_as(USER_STAGE_ONE, note, notify_on_login=1)

		# An unrelated edit while stage two is open: core reopened every Closed ToDo here.
		self.save_as("Administrator", note, content="edited")
		self.assertEqual(todo_status(note, USER_STAGE_ONE), ["Closed"])

		# After the last stage closes, further saves still leave both Closed.
		self.save_as(USER_STAGE_TWO, note, public=0)
		self.save_as("Administrator", note, content="edited again")
		self.assertEqual(todo_status(note, USER_STAGE_ONE), ["Closed"])
		self.assertEqual(todo_status(note, USER_STAGE_TWO), ["Closed"])

	def test_closed_todo_not_cancelled_when_a_later_stage_is_withdrawn(self):
		note = self.make_note()
		self.save_as(USER_STAGE_ONE, note, notify_on_login=1)

		# Someone else withdraws stage two: core cancelled every ToDo on the record.
		self.save_as("Administrator", note, public=0)
		self.assertEqual(todo_status(note, USER_STAGE_ONE), ["Closed"])
		self.assertEqual(todo_status(note, USER_STAGE_TWO), ["Cancelled"])

	def test_record_sent_back_assigns_a_new_todo(self):
		note = self.make_note()
		self.save_as(USER_STAGE_ONE, note, notify_on_login=1)

		# Sent back to stage one: the earlier Closed ToDo must not block a new one.
		self.save_as(USER_STAGE_TWO, note, notify_on_login=0)
		self.assertEqual(todo_status(note, USER_STAGE_TWO), ["Closed"])
		self.assertEqual(todo_status(note, USER_STAGE_ONE), ["Closed", "Open"])

	def test_reassignment_by_the_same_rule(self):
		note = self.make_note()

		frappe.set_user("Administrator")
		self.stage_one.do_assignment(note.as_dict())
		self.assertEqual(todo_status(note, USER_STAGE_ONE), ["Cancelled", "Open"])

		frappe.set_user(USER_STAGE_ONE)
		self.stage_one.do_assignment(note.as_dict())
		frappe.set_user("Administrator")
		self.assertEqual(todo_status(note, USER_STAGE_ONE), ["Cancelled", "Closed", "Open"])
