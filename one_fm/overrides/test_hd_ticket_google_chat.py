import json
from unittest.mock import MagicMock, PropertyMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.overrides import hd_ticket
from one_fm.overrides.hd_ticket import (
	TICKET_CHAT_CARD_NEW,
	TICKET_CHAT_CARD_OPENED,
	HDTicketOverride,
	enqueue_ticket_chat_card,
	post_ticket_chat_card,
	update_ticket,
)


class TestTicketGoogleChatTriggers(FrappeTestCase):
	"""Which saves queue a Google Chat card, and which do not."""

	def setUp(self):
		patchers = [
			# no outgoing Email Account on a test site
			patch("helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.HDTicket.send_acknowledgement_email"),
			patch("one_fm.overrides.hd_ticket.send_processa_message", None),
		]
		for patcher in patchers:
			patcher.start()
			self.addCleanup(patcher.stop)

		enqueue_patcher = patch("one_fm.overrides.hd_ticket.enqueue_ticket_chat_card")
		self.enqueue_card = enqueue_patcher.start()
		self.addCleanup(enqueue_patcher.stop)

	def make_ticket(self, start_status):
		ticket = frappe.new_doc("HD Ticket")
		ticket.update({
			"subject": "Google Chat thread test",
			"raised_by": "google.chat.thread.test@example.com",
			"priority": "Medium",
		})
		ticket.flags.ignore_mandatory = True
		with patch.object(
			HDTicketOverride, "default_open_status", new_callable=PropertyMock, return_value=start_status
		):
			ticket.insert(ignore_permissions=True)
		self.assertEqual(ticket.status, start_status)
		return ticket

	def card_types(self):
		return [c.args[1] for c in self.enqueue_card.call_args_list]

	def set_status(self, ticket, status):
		ticket.reload()
		ticket.status = status
		ticket.flags.ignore_mandatory = True
		ticket.save(ignore_permissions=True)

	def test_created_open_sends_only_the_creation_card(self):
		# on_update also runs during insert; it must not add an "opened" reply
		self.make_ticket("Open")
		self.assertEqual(self.card_types(), [TICKET_CHAT_CARD_NEW])

	def test_created_draft_sends_only_the_creation_card(self):
		self.make_ticket("Draft")
		self.assertEqual(self.card_types(), [TICKET_CHAT_CARD_NEW])

	def test_draft_to_open_sends_thread_reply(self):
		ticket = self.make_ticket("Draft")
		self.set_status(ticket, "Open")
		self.assertEqual(self.card_types(), [TICKET_CHAT_CARD_NEW, TICKET_CHAT_CARD_OPENED])
		self.assertEqual(self.enqueue_card.call_args.args[0].name, ticket.name)

	def test_saving_an_open_ticket_again_sends_nothing(self):
		ticket = self.make_ticket("Draft")
		self.set_status(ticket, "Open")
		ticket.reload()
		ticket.subject = "Google Chat thread test, edited"
		ticket.save(ignore_permissions=True)
		self.assertEqual(self.card_types(), [TICKET_CHAT_CARD_NEW, TICKET_CHAT_CARD_OPENED])

	def test_open_from_a_status_other_than_draft_sends_nothing(self):
		ticket = self.make_ticket("Open")
		self.set_status(ticket, "Replied")
		self.set_status(ticket, "Open")
		self.assertEqual(self.card_types(), [TICKET_CHAT_CARD_NEW])

	def test_draft_to_another_status_sends_nothing(self):
		ticket = self.make_ticket("Draft")
		self.set_status(ticket, "Replied")
		self.assertEqual(self.card_types(), [TICKET_CHAT_CARD_NEW])

	def test_edit_page_submit_on_draft_sends_thread_reply(self):
		ticket = self.make_ticket("Draft")
		# update_ticket commits; keep the test inside the rollback
		with patch.object(frappe.db, "commit"):
			update_ticket(ticket.name, json.dumps({"subject": "Edited from the ticket edit page"}))
		self.assertEqual(self.card_types(), [TICKET_CHAT_CARD_NEW, TICKET_CHAT_CARD_OPENED])

	def test_card_is_queued_after_commit_with_ticket_link(self):
		ticket = self.make_ticket("Draft")
		# the module attribute is patched in setUp; call the real function imported above
		with patch("one_fm.overrides.hd_ticket.frappe.enqueue") as enqueue:
			enqueue_ticket_chat_card(ticket, TICKET_CHAT_CARD_OPENED)
		kwargs = enqueue.call_args.kwargs
		self.assertEqual(enqueue.call_args.args[0], "one_fm.overrides.hd_ticket.post_ticket_chat_card")
		self.assertTrue(kwargs["enqueue_after_commit"])
		self.assertEqual(kwargs["queue"], "short")
		self.assertEqual(kwargs["ticket_name"], ticket.name)
		self.assertEqual(kwargs["card_type"], TICKET_CHAT_CARD_OPENED)
		self.assertIn(ticket.get_url(), kwargs["ticket_url"])


class TestTicketGoogleChatMessage(FrappeTestCase):
	"""What the background job sends to Google Chat."""

	def setUp(self):
		patcher = patch("helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.HDTicket.send_acknowledgement_email")
		patcher.start()
		self.addCleanup(patcher.stop)
		enqueue_patcher = patch("one_fm.overrides.hd_ticket.enqueue_ticket_chat_card")
		enqueue_patcher.start()
		self.addCleanup(enqueue_patcher.stop)

		ticket = frappe.new_doc("HD Ticket")
		ticket.update({
			"subject": "Google Chat card test",
			"raised_by": "google.chat.card.test@example.com",
			"priority": "Medium",
		})
		ticket.flags.ignore_mandatory = True
		ticket.insert(ignore_permissions=True)
		self.ticket = ticket

	def post(self, card_type, status=200, url="https://chat.example.com/messages?threadKey=x"):
		http = MagicMock()
		http.return_value.request.return_value = (MagicMock(status=status), b"{}")
		with patch("one_fm.overrides.hd_ticket.get_google_chat_messages_url", return_value=url) as get_url, \
			patch("one_fm.overrides.hd_ticket.Http", http), \
			patch("one_fm.overrides.hd_ticket.frappe.log_error") as log_error:
			post_ticket_chat_card(self.ticket.name, card_type, "https://example.com/ticket")
		return get_url, http, log_error

	def sent_text(self, http):
		body = json.loads(http.return_value.request.call_args.kwargs["body"])
		widgets = body["cards_v2"][0]["card"]["sections"][0]["widgets"]
		return widgets[0]["textParagraph"]["text"], widgets[1]["buttonList"]["buttons"][0]

	def test_thread_key_is_the_ticket_name(self):
		get_url, _http, _log = self.post(TICKET_CHAT_CARD_NEW)
		get_url.assert_called_once_with(self.ticket.name)

	def test_opened_card_carries_status_and_ticket_details(self):
		_get_url, http, log_error = self.post(TICKET_CHAT_CARD_OPENED)
		text, button = self.sent_text(http)
		self.assertIn("Ticket status changed from Draft to Open", text)
		self.assertIn(f"Name: {self.ticket.name}", text)
		self.assertIn(f"Status: {self.ticket.status}", text)
		self.assertIn("Priority: Medium", text)
		self.assertIn("First Response Due:", text)
		self.assertIn("Resolution Due:", text)
		self.assertEqual(button["onClick"]["openLink"]["url"], "https://example.com/ticket")
		log_error.assert_not_called()

	def test_new_card_keeps_creation_heading(self):
		_get_url, http, _log = self.post(TICKET_CHAT_CARD_NEW)
		text, _button = self.sent_text(http)
		self.assertIn("A new Issue has been created", text)

	def test_inactive_integration_sends_nothing(self):
		_get_url, http, log_error = self.post(TICKET_CHAT_CARD_NEW, url=None)
		http.return_value.request.assert_not_called()
		log_error.assert_not_called()

	def test_google_refusal_is_logged(self):
		_get_url, _http, log_error = self.post(TICKET_CHAT_CARD_NEW, status=429)
		log_error.assert_called_once()

	def test_request_has_a_timeout(self):
		_get_url, http, _log = self.post(TICKET_CHAT_CARD_NEW)
		http.assert_called_once_with(timeout=hd_ticket.GOOGLE_CHAT_TIMEOUT)


class TestGoogleChatThreadUrl(FrappeTestCase):
	def integration_docs(self, active):
		default = MagicMock(integration_setting=[MagicMock(app_name="Google Chat")])
		google_chat = MagicMock(active=active, url="https://chat.googleapis.com/v1")
		google_chat.api_parameter = [MagicMock()]
		google_chat.api_parameter[0].get_password.return_value = "SPACE"
		google_chat.get_password.side_effect = lambda field: {"api_key": "KEY", "api_token": "TOKEN"}[field]
		return lambda doctype, *args: default if doctype == "Default API Integration" else google_chat

	def test_url_posts_into_the_ticket_thread(self):
		# HD Ticket names are autoincrement, so the thread key arrives as an int
		with patch("one_fm.overrides.hd_ticket.frappe.get_doc", side_effect=self.integration_docs(True)):
			url = hd_ticket.get_google_chat_messages_url(12345)
		self.assertEqual(
			url,
			"https://chat.googleapis.com/v1/spaces/SPACE/messages?key=KEY&token=TOKEN"
			"&threadKey=12345&messageReplyOption=REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD",
		)

	def test_inactive_integration_gives_no_url(self):
		with patch("one_fm.overrides.hd_ticket.frappe.get_doc", side_effect=self.integration_docs(False)):
			self.assertIsNone(hd_ticket.get_google_chat_messages_url("12345"))
