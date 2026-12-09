from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides.hd_ticket import has_cid_images, replace_cid_images

SIGNATURE = '<img src="https://cdn.example.com/logo.png">'
RAW_BODY = f'<div><p>See the picture</p><img src="cid:ii_abc123">{SIGNATURE}</div>'
SAVED_BODY = (
	'<div dir="ltr"><p>See the picture</p>'
	'<img src="/private/files/shot.png?fid=abc" alt="shot.png">'
	f"{SIGNATURE}</div>"
)


class TestReplaceCidImages(FrappeTestCase):
	def test_cid_source_replaced_by_saved_file(self):
		fixed = replace_cid_images(RAW_BODY, SAVED_BODY)
		self.assertIn('src="/private/files/shot.png?fid=abc"', fixed)
		self.assertNotIn("cid:", fixed)
		# the rest of the description is left exactly as it was
		self.assertEqual(fixed, RAW_BODY.replace("cid:ii_abc123", "/private/files/shot.png?fid=abc"))

	def test_unchanged_while_content_still_has_cid(self):
		self.assertEqual(replace_cid_images(RAW_BODY, RAW_BODY), RAW_BODY)

	def test_unchanged_when_image_count_differs(self):
		other_body = '<p>reply</p><img src="/files/other.png">'
		self.assertEqual(replace_cid_images(RAW_BODY, other_body), RAW_BODY)

	def test_empty_values(self):
		self.assertIsNone(replace_cid_images(None, SAVED_BODY))
		self.assertEqual(replace_cid_images(RAW_BODY, None), RAW_BODY)
		self.assertFalse(has_cid_images(None))
		self.assertTrue(has_cid_images(RAW_BODY))
		self.assertFalse(has_cid_images(SAVED_BODY))


class TestTicketDescriptionFromEmail(FrappeTestCase):
	def setUp(self):
		# no outgoing Email Account on a test site
		patcher = patch(
			"helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.HDTicket.send_acknowledgement_email"
		)
		patcher.start()
		self.addCleanup(patcher.stop)

	def make_ticket(self):
		ticket = frappe.new_doc("HD Ticket")
		ticket.update({
			"subject": "Inline image test",
			"raised_by": "inline.image.test@example.com",
			"priority": "Medium",
		})
		ticket.flags.ignore_mandatory = True
		ticket.insert(ignore_permissions=True)
		return ticket

	def receive_email(self, ticket, raw_content, saved_content):
		"""Mimic frappe.email.receive: insert with the raw body, then save the
		body again once the inline images are stored as files."""
		communication = frappe.get_doc({
			"doctype": "Communication",
			"communication_type": "Communication",
			"communication_medium": "Email",
			"sent_or_received": "Received",
			"sender": "inline.image.test@example.com",
			"subject": ticket.subject,
			"content": raw_content,
			"reference_doctype": "HD Ticket",
			"reference_name": ticket.name,
		})
		communication.flags.in_receive = True
		communication.insert(ignore_permissions=True)
		communication.reload()
		communication.content = saved_content
		communication.save(ignore_permissions=True)
		return communication

	def test_opening_email_images_point_at_saved_files(self):
		ticket = self.make_ticket()
		self.receive_email(ticket, RAW_BODY, SAVED_BODY)

		description = frappe.db.get_value("HD Ticket", ticket.name, "description")
		self.assertIn("/private/files/shot.png?fid=abc", description)
		self.assertFalse(has_cid_images(description))

	def test_later_reply_does_not_rewrite_description(self):
		ticket = self.make_ticket()
		frappe.db.set_value("HD Ticket", ticket.name, "description", RAW_BODY)
		# an opening email already on the ticket, still holding cid links
		self.receive_email(ticket, "<p>opening</p>", "<p>opening</p>")
		frappe.db.set_value("HD Ticket", ticket.name, "description", RAW_BODY)

		reply_raw = '<p>reply</p><img src="cid:ii_reply"><img src="https://cdn.example.com/logo.png">'
		reply_saved = '<p>reply</p><img src="/private/files/reply.png"><img src="https://cdn.example.com/logo.png">'
		self.receive_email(ticket, reply_raw, reply_saved)

		description = frappe.db.get_value("HD Ticket", ticket.name, "description")
		self.assertNotIn("reply.png", description)
