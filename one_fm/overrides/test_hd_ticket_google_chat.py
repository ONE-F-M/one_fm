import json
import time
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
	send_ticket_chat_card,
	update_ticket,
)


def ensure_draft_ticket_status():
	# "Draft" comes from a one_fm patch, and patches do not run on a freshly installed test site
	if not frappe.db.exists("HD Ticket Status", "Draft"):
		frappe.get_doc({
			"doctype": "HD Ticket Status",
			"label_agent": "Draft",
			"color": "Gray",
			"enabled": 1,
			"category": "Paused",
		}).insert(ignore_permissions=True)


class TestTicketGoogleChatTriggers(FrappeTestCase):
	"""Which saves post a Google Chat card, and how: right away on creation, queued on Draft to Open."""

	def setUp(self):
		ensure_draft_ticket_status()
		patchers = [
			# no outgoing Email Account on a test site
			patch("helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.HDTicket.send_acknowledgement_email"),
			patch("one_fm.overrides.hd_ticket.send_processa_message", None),
		]
		for patcher in patchers:
			patcher.start()
			self.addCleanup(patcher.stop)

		send_patcher = patch("one_fm.overrides.hd_ticket.send_ticket_chat_card")
		self.send_now = send_patcher.start()
		self.addCleanup(send_patcher.stop)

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

	def sent_now(self):
		return [c.args[1] for c in self.send_now.call_args_list]

	def queued(self):
		return [c.args[1] for c in self.enqueue_card.call_args_list]

	def set_status(self, ticket, status):
		ticket.reload()
		ticket.status = status
		ticket.flags.ignore_mandatory = True
		ticket.save(ignore_permissions=True)

	def test_created_open_sends_creation_card_right_away_and_nothing_else(self):
		# on_update also runs during insert; it must not add an "opened" reply
		ticket = self.make_ticket("Open")
		self.assertEqual(self.sent_now(), [TICKET_CHAT_CARD_NEW])
		self.assertEqual(self.queued(), [])
		sent_ticket, _card_type, ticket_url = self.send_now.call_args.args
		self.assertEqual(sent_ticket.name, ticket.name)
		self.assertIn(ticket.get_url(), ticket_url)

	def test_created_draft_sends_creation_card_right_away_and_nothing_else(self):
		self.make_ticket("Draft")
		self.assertEqual(self.sent_now(), [TICKET_CHAT_CARD_NEW])
		self.assertEqual(self.queued(), [])

	def test_draft_to_open_queues_thread_reply(self):
		ticket = self.make_ticket("Draft")
		self.set_status(ticket, "Open")
		self.assertEqual(self.sent_now(), [TICKET_CHAT_CARD_NEW])
		self.assertEqual(self.queued(), [TICKET_CHAT_CARD_OPENED])
		self.assertEqual(self.enqueue_card.call_args.args[0].name, ticket.name)

	def test_saving_an_open_ticket_again_sends_nothing(self):
		ticket = self.make_ticket("Draft")
		self.set_status(ticket, "Open")
		ticket.reload()
		ticket.subject = "Google Chat thread test, edited"
		ticket.save(ignore_permissions=True)
		self.assertEqual(self.sent_now(), [TICKET_CHAT_CARD_NEW])
		self.assertEqual(self.queued(), [TICKET_CHAT_CARD_OPENED])

	def test_open_from_a_status_other_than_draft_sends_nothing(self):
		ticket = self.make_ticket("Open")
		self.set_status(ticket, "Replied")
		self.set_status(ticket, "Open")
		self.assertEqual(self.sent_now(), [TICKET_CHAT_CARD_NEW])
		self.assertEqual(self.queued(), [])

	def test_draft_to_another_status_sends_nothing(self):
		ticket = self.make_ticket("Draft")
		self.set_status(ticket, "Replied")
		self.assertEqual(self.sent_now(), [TICKET_CHAT_CARD_NEW])
		self.assertEqual(self.queued(), [])

	def test_edit_page_submit_on_draft_queues_thread_reply(self):
		ticket = self.make_ticket("Draft")
		# update_ticket commits; keep the test inside the rollback
		with patch.object(frappe.db, "commit"):
			update_ticket(ticket.name, json.dumps({"subject": "Edited from the ticket edit page"}))
		self.assertEqual(self.queued(), [TICKET_CHAT_CARD_OPENED])

	def test_reply_is_queued_after_commit_with_ticket_link(self):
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
	"""What is sent to Google Chat, by the direct send and by the background job."""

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
		# never reach Google from a test: block the creation card for the fixture ticket
		with patch("one_fm.overrides.hd_ticket.send_ticket_chat_card"):
			ticket.insert(ignore_permissions=True)
		self.ticket = ticket

	def post(self, card_type, status=200, url="https://chat.example.com/messages?threadKey=x", content=b"{}"):
		http = MagicMock()
		http.return_value.request.return_value = (MagicMock(status=status), content)
		with patch("one_fm.overrides.hd_ticket.get_google_chat_messages_url", return_value=url) as get_url, \
			patch("one_fm.overrides.hd_ticket.Http", http), \
			patch("one_fm.overrides.hd_ticket.frappe.log_error") as log_error:
			post_ticket_chat_card(self.ticket.name, card_type, "https://example.com/ticket")
		return get_url, http, log_error

	def sent_body(self, http):
		return json.loads(http.return_value.request.call_args.kwargs["body"])

	def sent_text(self, http):
		widgets = self.sent_body(http)["cards_v2"][0]["card"]["sections"][0]["widgets"]
		return widgets[0]["textParagraph"]["text"], widgets[1]["buttonList"]["buttons"][0]

	def thread_key(self):
		return f"{frappe.local.site}-hd-ticket-{self.ticket.name}"

	def test_thread_key_is_site_and_ticket_in_url_and_body(self):
		get_url, http, _log = self.post(TICKET_CHAT_CARD_NEW)
		# the site prefix keeps a staging or local copy out of production ticket threads
		get_url.assert_called_once_with(self.thread_key())
		self.assertEqual(self.sent_body(http)["thread"], {"threadKey": self.thread_key()})

	def test_body_is_plain_text_without_scripts(self):
		self.ticket.db_set(
			"description",
			'<div><p>Hello&nbsp;team,</p><p>Price &lt;5 &amp; urgent</p>'
			'<script>alert(1)</script><style>p {color: red}</style><b>bold</b></div>',
		)
		_get_url, http, _log = self.post(TICKET_CHAT_CARD_NEW)
		text, _button = self.sent_text(http)
		self.assertIn("Body: Hello team, Price &lt;5 &amp; urgent bold<br>", text)
		self.assertNotIn("alert", text)
		self.assertNotIn("color", text)

	def test_long_body_is_capped(self):
		self.ticket.db_set("description", "<p>" + "word " * 5000 + "</p>")
		_get_url, http, _log = self.post(TICKET_CHAT_CARD_NEW)
		text, _button = self.sent_text(http)
		body = text.split("Body: ", 1)[1].split("<br>", 1)[0]
		self.assertTrue(body.endswith("..."))
		self.assertLessEqual(len(body), hd_ticket.GOOGLE_CHAT_BODY_LIMIT + 3)
		# the whole message stays well under Google's 32,000 byte limit
		self.assertLess(len(http.return_value.request.call_args.kwargs["body"].encode()), 32000)

	def test_body_cleanup_handles_unclosed_and_mixed_case_blocks(self):
		self.assertEqual(
			hd_ticket.get_ticket_chat_body('<p>a</p><SCRIPT type="x">alert(1)</Script ><p>b</p>'), "a b"
		)
		# an unclosed block hides everything after it rather than leaking script text
		self.assertEqual(hd_ticket.get_ticket_chat_body("before <style>p {} after"), "before")
		self.assertEqual(hd_ticket.get_ticket_chat_body(None), "")

	def test_body_cleanup_stays_fast_on_crafted_input(self):
		# runs inside the ticket insert (email pull included); a quadratic pattern took about a
		# minute on inputs like these
		crafted = ["<script x " * 50000, "a<" * 250000, "<script>x</script>ok " * 50000]
		for description in crafted:
			started = time.perf_counter()
			hd_ticket.get_ticket_chat_body(description)
			self.assertLess(time.perf_counter() - started, 2)

	def test_subject_and_raised_by_are_escaped(self):
		self.ticket.db_set("subject", "<b>Bold & <i>markup</i></b>")
		_get_url, http, _log = self.post(TICKET_CHAT_CARD_NEW)
		text, _button = self.sent_text(http)
		self.assertIn("Subject: &lt;b&gt;Bold &amp; &lt;i&gt;markup&lt;/i&gt;&lt;/b&gt; <br>", text)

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

	def test_google_refusal_is_logged_against_the_ticket(self):
		_get_url, _http, log_error = self.post(TICKET_CHAT_CARD_NEW, status=429)
		log_error.assert_called_once()
		kwargs = log_error.call_args.kwargs
		self.assertEqual(kwargs["reference_doctype"], "HD Ticket")
		self.assertEqual(kwargs["reference_name"], self.ticket.name)
		# the message is the same for every ticket, so repeats of one failure read as one issue
		self.assertNotIn(str(self.ticket.name), kwargs["message"])
		self.assertIn("HTTP 429", kwargs["message"])

	def test_refusal_text_is_decoded_and_masked(self):
		content = b'{"error": "bad request for /messages?key=SECRETKEY&token=SECRETTOKEN"}'
		_get_url, _http, log_error = self.post(TICKET_CHAT_CARD_NEW, status=400, content=content)
		message = log_error.call_args.kwargs["message"]
		self.assertNotIn("b'", message)
		self.assertNotIn("SECRETKEY", message)
		self.assertNotIn("SECRETTOKEN", message)
		self.assertIn("key=****&token=****", message)

	def test_exception_text_is_masked(self):
		# an invalid webhook URL puts the whole URL into the exception message
		http = MagicMock()
		http.return_value.request.side_effect = ValueError(
			"Invalid URL https://chat.googleapis.com/v1/spaces/S/messages?key=SECRETKEY&token=SECRETTOKEN"
		)
		with patch("one_fm.overrides.hd_ticket.get_google_chat_messages_url", return_value="https://x"), \
			patch("one_fm.overrides.hd_ticket.Http", http), \
			patch("one_fm.overrides.hd_ticket.frappe.log_error") as log_error:
			send_ticket_chat_card(self.ticket, TICKET_CHAT_CARD_NEW, "https://example.com/ticket")
		message = log_error.call_args.kwargs["message"]
		self.assertIn("Invalid URL", message)
		self.assertNotIn("SECRETKEY", message)
		self.assertNotIn("SECRETTOKEN", message)

	def test_direct_send_posts_the_creation_card(self):
		http = MagicMock()
		http.return_value.request.return_value = (MagicMock(status=200), b"{}")
		with patch("one_fm.overrides.hd_ticket.get_google_chat_messages_url", return_value="https://chat.example.com") as get_url, \
			patch("one_fm.overrides.hd_ticket.Http", http), \
			patch("one_fm.overrides.hd_ticket.frappe.log_error") as log_error:
			send_ticket_chat_card(self.ticket, TICKET_CHAT_CARD_NEW, "https://example.com/ticket")
		get_url.assert_called_once_with(self.thread_key())
		text, _button = self.sent_text(http)
		self.assertIn("A new Issue has been created", text)
		http.assert_called_once_with(timeout=hd_ticket.GOOGLE_CHAT_TIMEOUT)
		log_error.assert_not_called()

	def test_job_for_a_missing_ticket_logs_and_sends_nothing(self):
		http = MagicMock()
		with patch("one_fm.overrides.hd_ticket.Http", http), \
			patch("one_fm.overrides.hd_ticket.frappe.log_error") as log_error:
			post_ticket_chat_card("no-such-ticket", TICKET_CHAT_CARD_OPENED, "https://example.com/ticket")
		http.return_value.request.assert_not_called()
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
		with patch("one_fm.overrides.hd_ticket.frappe.get_doc", side_effect=self.integration_docs(True)):
			url = hd_ticket.get_google_chat_messages_url("one-fm.com-hd-ticket-12345")
		self.assertEqual(
			url,
			"https://chat.googleapis.com/v1/spaces/SPACE/messages?key=KEY&token=TOKEN"
			"&threadKey=one-fm.com-hd-ticket-12345&messageReplyOption=REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD",
		)

	def test_thread_key_carries_site_and_ticket(self):
		# HD Ticket names can arrive as int
		self.assertEqual(hd_ticket.get_ticket_chat_thread_key(12345), f"{frappe.local.site}-hd-ticket-12345")

	def test_inactive_integration_gives_no_url(self):
		with patch("one_fm.overrides.hd_ticket.frappe.get_doc", side_effect=self.integration_docs(False)):
			self.assertIsNone(hd_ticket.get_google_chat_messages_url("12345"))
