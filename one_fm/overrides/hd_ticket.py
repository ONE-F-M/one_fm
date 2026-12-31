import frappe, requests, re, json, html
from frappe import _
from frappe.utils import getdate, now, get_fullname, format_datetime
from json import dumps
from urllib.parse import quote
from httplib2 import Http
from frappe.desk.form.assign_to import get as get_assignments,add as add_assignment
from helpdesk.helpdesk.doctype.hd_ticket.hd_ticket import HDTicket
from one_fm.api.doc_events import get_employee_user_id
from one_fm.utils import response
from frappe.utils.password import get_decrypted_password
from frappe.utils.caching import redis_cache
try:
    from processa.api import send_message as send_processa_message
except ImportError:
    send_processa_message = None

TICKET_CHAT_CARD_NEW = "new"
TICKET_CHAT_CARD_OPENED = "opened"
GOOGLE_CHAT_TIMEOUT = 30
# Characters of the ticket description shown on the card; Google refuses messages over 32,000 bytes
GOOGLE_CHAT_BODY_LIMIT = 2000
GOOGLE_CHAT_ERROR_TEXT_LIMIT = 2000
# Each pattern only moves forward, so cleaning a description stays linear in its length even for
# crafted email bodies (many unclosed "<" or "<script"); this runs inside the ticket insert
SCRIPT_STYLE_OPEN = re.compile(r"<(script|style)\b", re.IGNORECASE)
SCRIPT_STYLE_CLOSE = {
    "script": re.compile(r"</script\b[^<>]*>", re.IGNORECASE),
    "style": re.compile(r"</style\b[^<>]*>", re.IGNORECASE),
}
HTML_TAG = re.compile(r"<[^<>]*>")
WEBHOOK_SECRET_PATTERN = re.compile(r"\b(key|token)=[^&\s'\"<>]+", re.IGNORECASE)

class HDTicketOverride(HDTicket):
    @property
    def default_open_status(self):
        # Tickets created from the support email inbox (incoming mail) should
        # start as Draft; all other tickets use the SLA/HD Settings default.
        # When Frappe creates a ticket from an inbound email, it populates the
        # `email_account` field (HD Ticket's recipient_account_field) before the
        # doc is validated, so its presence on a new ticket signals email origin.
        if self.is_new() and self.get("email_account"):
            return "Draft"

        return frappe.db.get_value(
            "HD Service Level Agreement",
            self.sla,
            "default_ticket_status",
        ) or frappe.db.get_single_value("HD Settings", "default_ticket_status")

    def validate(self):
        super().validate()
        self.validate_hd_ticket()

    def validate_hd_ticket(self):
        bug_buster = frappe.get_all("Bug Buster",{'docstatus':1,'from_date':['<=',getdate()],'to_date':['>=',getdate()]},['employee'])
        if bug_buster:
            emp_user = frappe.get_value("Employee",bug_buster[0].employee,'user_id')
            if emp_user:
                self.custom_bug_buster = emp_user

        if (self.status == "Closed" or self.status == "Resolved") and not self.resolution_details:
            frappe.throw(_("Please fill in Resolution Details before closing the ticket."))

        if self.status == "Pending Deployment" and not self.resolution_details:
            frappe.throw(_("Please fill in Resolution Details before updating the status to Pending Deployment."))

    def on_update(self):
        super().on_update()
        self.apply_ticket_escalation()
        self.update_helpdesk_process_message()
        self.send_open_status_chat_reply()

    def apply_ticket_escalation(self):
        if self.agreement_status != 'Failed':
            return

        additional_settings = frappe.get_single("HD Additional Settings")
        escalation_priorities = [record.priority for record in additional_settings.escalation_priorities]
        escalation_ticket_types = [record.ticket_type for record in additional_settings.escalation_ticket_types]

        if self.priority not in escalation_priorities and self.ticket_type not in escalation_ticket_types:
            return

        # Fetch bug buster and his reports to details
        bug_buster = frappe.db.exists("Employee", {'user_id': self.custom_bug_buster})
        if not bug_buster:
            return

        bug_buster_reports_to_user_id = get_employee_user_id(frappe.db.get_value('Employee', bug_buster, 'reports_to'))

        # Fetch doc current assignments
        doc_assignments = [assignment.owner for assignment in get_assignments({'doctype': self.doctype, 'name': self.name})]

        # If reports to is not assigned then add assignment
        if bug_buster_reports_to_user_id not in doc_assignments:
            add_assignment({
                'assign_to': [bug_buster_reports_to_user_id],
                'doctype': self.doctype,
                'name': self.name,
                'description': _('HD Ticket {0} has been assigned to you due to escalation for failed SLA').format(self.name),
            })
    
    def update_helpdesk_process_message(self):
        if not send_processa_message:
            return
        previous_doc = self.get_doc_before_save()
        if not previous_doc:
            return
        message_name = False
        if self.has_value_changed("status") and previous_doc.status == "Resolved":
            if self.status == "Open":
                message_name = "hd_ticket_re_open"
            if self.status == "Closed":
                message_name = "hd_ticket_closed"
        if message_name:
            try:
                send_processa_message(
                    message_name=message_name,
                    context_doctype="HD Ticket",
                    context_docname=self.name
                )
            except Exception as e:
                frappe.log_error(message=frappe.get_traceback(), title="Processa Message Error (HD Ticket Raiser Review)")

    def after_insert(self):
        super().after_insert()
        self.send_google_chat_notification()

    def send_google_chat_notification(self):
        """Post the new ticket card to Google Chat right away. It starts this ticket's thread."""
        send_ticket_chat_card(self, TICKET_CHAT_CARD_NEW, frappe.utils.get_url(self.get_url()))

    def send_open_status_chat_reply(self):
        """Reply in the ticket's Google Chat thread when it moves from Draft to Open."""
        previous_doc = self.get_doc_before_save()
        # on_update also runs during insert; the creation card already covers new tickets
        if not previous_doc:
            return
        if previous_doc.status == "Draft" and self.status == "Open":
            enqueue_ticket_chat_card(self, TICKET_CHAT_CARD_OPENED)

    @property
    def get_name_for_mailing(self):
        try:
            employee_name = frappe.db.get_value("Employee", {"user_id": self.raised_by}, "employee_name")
            if employee_name:
                return employee_name
            return self.raised_by.split("@")[0]
        except (AttributeError, IndexError):
            return self.raised_by

    def on_communication_update(self, c):
        # If communication is incoming, then it is a reply from customer, and ticket must
        # be reopened.

        if not self.is_new() and c.sent_or_received == "Received" and self.status != "Draft":
            self.status = "Open"

        # If communication is outgoing, it must be a reply from agent
        if c.sent_or_received == "Sent":
            # Set first response date if not set already
            self.first_responded_on = (
                self.first_responded_on or frappe.utils.now_datetime()
            )

            if frappe.db.get_single_value("HD Settings", "auto_update_status"):
                self.status = "Replied"

        # Fetch description from communication if not set already. This might not be needed
        # anymore as a communication is created when a ticket is created.
        self.description = self.description or c.content
        self.repair_description_inline_images(c)
        self.flags.ignore_mandatory = True
        # Save the ticket, allowing for hooks to run.
        self.save()

    def repair_description_inline_images(self, c):
        """Point the description's email inline images at the saved files.

        Frappe inserts an incoming Communication with the raw mail body, whose
        pasted pictures are <img src="cid:...">, and only swaps those for the
        saved file URLs on a second save. The description is copied on the
        first one, and the `or` above keeps that copy afterwards, so the edit
        ticket page (which renders the description) shows a broken image.

        Only the ticket's opening email is used, so a later reply never
        rewrites a description an agent or the raiser may have edited.
        """
        if c.sent_or_received != "Received" or not has_cid_images(self.description):
            return

        first_received = frappe.db.get_value(
            "Communication",
            {
                "reference_doctype": "HD Ticket",
                "reference_name": self.name,
                "sent_or_received": "Received",
            },
            "name",
            order_by="creation asc",
        )
        if first_received != c.name:
            return

        self.description = replace_cid_images(self.description, c.content)


def enqueue_ticket_chat_card(ticket, card_type):
    """Send the ticket's Google Chat card after commit, so a slow Google call never delays the save.

    Used for status updates. The creation card is sent directly from after_insert.

    The link is built here, in the original request, so it keeps the host the user is on.
    """
    frappe.enqueue(
        "one_fm.overrides.hd_ticket.post_ticket_chat_card",
        queue="short",
        enqueue_after_commit=True,
        ticket_name=ticket.name,
        card_type=card_type,
        ticket_url=frappe.utils.get_url(ticket.get_url()),
    )


def get_ticket_chat_thread_key(ticket_name):
    """Thread key for a ticket's Google Chat thread.

    Prefixed with the site so a staging or local copy of production never posts into the
    thread of a real production ticket that has the same number.
    """
    return f"{frappe.local.site}-hd-ticket-{ticket_name}"


def mask_webhook_secrets(text):
    """Hide the webhook key and token in text that is about to be logged."""
    return WEBHOOK_SECRET_PATTERN.sub(r"\1=****", text or "")


def remove_script_style_blocks(text):
    """Drop <script> and <style> blocks, and everything after one that is never closed."""
    parts = []
    pos = 0
    while True:
        opening = SCRIPT_STYLE_OPEN.search(text, pos)
        if not opening:
            parts.append(text[pos:])
            break
        parts.append(text[pos:opening.start()])
        parts.append(" ")
        closing = SCRIPT_STYLE_CLOSE[opening.group(1).lower()].search(text, opening.end())
        if not closing:
            break
        pos = closing.end()
    return "".join(parts)


def get_ticket_chat_body(description):
    """Plain text version of the ticket description, capped so the card stays under Google's size limit."""
    text = remove_script_style_blocks(description or "")
    # a space per tag keeps words from separate paragraphs and lines apart
    text = html.unescape(HTML_TAG.sub(" ", text))
    text = " ".join(text.split())
    if len(text) > GOOGLE_CHAT_BODY_LIMIT:
        text = text[:GOOGLE_CHAT_BODY_LIMIT].rstrip() + "..."
    return html.escape(text)


def get_google_chat_messages_url(thread_key):
    """Return the Google Chat webhook URL that posts into the thread for thread_key, or None when inactive.

    Every message with the same thread key lands in one thread; if that thread cannot be found,
    Google starts a new one instead of failing.
    """
    default_api_integration = frappe.get_doc("Default API Integration")

    google_chat = frappe.get_doc("API Integration",
        [i for i in default_api_integration.integration_setting
            if i.app_name=='Google Chat'][0].app_name)

    if not google_chat.active:
        return None

    return (
        f"{google_chat.url}/spaces/{google_chat.api_parameter[0].get_password('value')}/messages"
        f"?key={google_chat.get_password('api_key')}&token={google_chat.get_password('api_token')}"
        f"&threadKey={quote(str(thread_key), safe='')}"
        "&messageReplyOption=REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD"
    )


def get_ticket_chat_heading(card_type):
    if card_type == TICKET_CHAT_CARD_OPENED:
        return _("Ticket status changed from Draft to Open")
    return _("A new Issue has been created")


def build_ticket_chat_card(ticket, card_type, ticket_url, thread_key):
    """Card with the ticket details and an Open Document button, posted into the ticket's thread."""
    not_set = _("Not set")
    first_response_due = format_datetime(ticket.response_by) if ticket.response_by else not_set
    resolution_due = format_datetime(ticket.resolution_by) if ticket.resolution_by else not_set

    message = f"""<b>{get_ticket_chat_heading(card_type)}</b><br>
        <i>Details:</i> <br>
        Subject: {html.escape(ticket.subject or "")} <br>
        Name: {ticket.name} <br>
        Status: {ticket.status} <br>
        Priority: {ticket.priority or not_set} <br>
        First Response Due: {first_response_due} <br>
        Resolution Due: {resolution_due} <br>
        Raised By (Email): {html.escape(ticket.raised_by or "")} <br>
        Body: {get_ticket_chat_body(ticket.description)}<br>
        """

    return {
        # Google documents the webhook thread key in the body; the URL carries it as well
        "thread": {"threadKey": thread_key},
        "cards_v2": [
            {
                "card_id": "IssueCard",
                "card": {
                    "sections": [
                        {
                            "widgets": [
                                {"textParagraph": {"text": message}},
                                {
                                    "buttonList": {
                                        "buttons": [
                                            {
                                                "text": "Open Document",
                                                "onClick": {"openLink": {"url": ticket_url}},
                                            },
                                        ]
                                    }
                                },
                            ]
                        }
                    ]
                },
            }
        ]
    }


def post_ticket_chat_card(ticket_name, card_type, ticket_url):
    """Background job: post the ticket card into the ticket's Google Chat thread."""
    try:
        ticket = frappe.get_doc("HD Ticket", ticket_name)
    except Exception:
        frappe.log_error(message=frappe.get_traceback(), title="Error while sending google notification")
        return
    send_ticket_chat_card(ticket, card_type, ticket_url)


def send_ticket_chat_card(ticket, card_type, ticket_url):
    """Post the ticket card into the ticket's Google Chat thread. Failures are logged, never raised."""
    ticket_name = ticket.name
    try:
        thread_key = get_ticket_chat_thread_key(ticket_name)
        url = get_google_chat_messages_url(thread_key)
        if not url:
            return

        bot_message = build_ticket_chat_card(ticket, card_type, ticket_url, thread_key)

        response, content = Http(timeout=GOOGLE_CHAT_TIMEOUT).request(
            uri=url,
            method="POST",
            headers={"Content-Type": "application/json; charset=UTF-8"},
            body=dumps(bot_message),
        )
        if response.status >= 400:
            # Same message for every ticket (the ticket is in the reference), so repeats of one
            # Google failure read as one issue rather than one per ticket
            # UTF-8 is at most 4 bytes a character, so this slice always covers the text limit
            response_text = (content or b"")[:GOOGLE_CHAT_ERROR_TEXT_LIMIT * 4].decode("utf-8", "replace")
            response_text = response_text[:GOOGLE_CHAT_ERROR_TEXT_LIMIT]
            frappe.log_error(
                message=mask_webhook_secrets(
                    f"Google Chat refused the message: HTTP {response.status}\n{response_text}"
                ),
                title="Error while sending google notification",
                reference_doctype="HD Ticket",
                reference_name=ticket_name,
            )
    except Exception:
        # an invalid webhook URL puts the whole URL, key and token included, in the exception text
        frappe.log_error(
            message=mask_webhook_secrets(frappe.get_traceback()),
            title="Error while sending google notification",
            reference_doctype="HD Ticket",
            reference_name=ticket_name,
        )


IMG_SRC = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*(["'])(.*?)\1""", re.IGNORECASE | re.DOTALL)


def has_cid_images(html):
    return any(m.group(2).startswith("cid:") for m in IMG_SRC.finditer(html or ""))


def replace_cid_images(description, content):
    """Swap each cid: image source in `description` for the source in the same
    position of `content`, the same mail body after Frappe saved its inline
    images. Nothing changes unless both hold the same number of images, so a
    body that is not the one the description came from is never applied.
    """
    description_images = list(IMG_SRC.finditer(description or ""))
    content_sources = [m.group(2) for m in IMG_SRC.finditer(content or "")]
    if not description_images or len(description_images) != len(content_sources):
        return description

    parts = []
    last = 0
    for match, new_src in zip(description_images, content_sources):
        old_src = match.group(2)
        if not old_src.startswith("cid:") or new_src.startswith("cid:"):
            continue
        start, end = match.span(2)
        parts.append(description[last:start])
        parts.append(new_src)
        last = end
    parts.append(description[last:])
    return "".join(parts)


CLEANER = re.compile('<.*?>')

def cleanhtml(raw_html):
  cleantext = re.sub(CLEANER, '', raw_html)
  return cleantext.replace("\t", "").replace("\n", "")



@frappe.whitelist()
def get_ticket_details(name: str):
    # Fetch the full document to get all custom fields
    try:
        ticket_doc = frappe.get_doc('HD Ticket', name)
    except frappe.DoesNotExistError:
        frappe.throw(_("Ticket not found"), frappe.DoesNotExistError)
    return {
        "message": "Operation Successful",
        "status_code": 200,
        "data": ticket_doc.as_dict(),  # Include full document to access all custom fields
    }

@frappe.whitelist()
def update_ticket(name: str, updates: str):
    """
    Method to update HD Ticket from the ticket edit page. This method will update the ticket with the provided updates and set the status to "Open".
    updates: JSON string with keys subject, description, type, priority, attachments, etc.
    """

    doc = frappe.get_doc("HD Ticket", name)
    try:
        updates_dict = json.loads(updates)
    except Exception:
        frappe.throw(_("Invalid updates JSON"))

    for field, value in updates_dict.items():
        setattr(doc, field, value)

    doc.status = "Open"

    doc.flags.ignore_mandatory = True
    doc.save(ignore_permissions=True)
    frappe.db.commit()

    if send_processa_message:
        try:
            send_processa_message(
                message_name="hd_ticket_update",
                context_doctype="HD Ticket",
                context_docname=name
            )
        except Exception as e:
            frappe.log_error(message=frappe.get_traceback(), title="Processa Message Error (HD Ticket Update)")

    return {
        "message": "Operation Successful",
        "status_code": 201,
    }

@frappe.whitelist()
def get_reference_doctypes():
    """Options for the Reference Doctype field on the portal ticket forms.

    The stock Link control calls frappe.desk.search.search_link on every
    keystroke. Against DocType that is ~1700 rows behind a LIKE and a
    permission check, so each search costs a round trip and the dropdown feels
    like it hangs. The list is small in bytes and barely ever changes, so we
    send it once and let the Autocomplete filter it client side - after the
    first (cached) call, typing is instant.

    Child tables are excluded: they are never a standalone reference.
    """
    return _get_reference_doctypes()


@redis_cache(ttl=3600)
def _get_reference_doctypes():
    # get_all, not get_list: DocType read permission is restricted to System
    # Manager, so a permission-checked query would return nothing for the staff
    # who actually raise tickets. Only doctype *names* are exposed, and the
    # endpoint still requires an authenticated session.
    return frappe.get_all(
        "DocType",
        filters={"istable": 0},
        pluck="name",
        order_by="name",
    )

@frappe.whitelist()
def create_github_issue(name, description):
    """
    Create a GitHub issue from an HD Ticket
    """
    try:
        doc = frappe.get_doc("HD Ticket", name)
        doc_link = frappe.utils.get_url(f"/app/hd-ticket/{doc.name}")

        # Use fallback if description is not provided
        description = cleanhtml(description) or doc.subject

        # Get GitHub credentials from site_config.json
        github_token = get_github_api_token(doc.custom_bug_buster)
        if not github_token:
            frappe.msgprint("GitHub token not found for user, please set it in your HD Agent profile")
            return {'error': 'GitHub Issue Error', 'message': "GitHub token not found for user, please set it in your HD Agent profile"}
        github_repo_owner = frappe.conf.get("github_repo_owner")
        github_repo_name = frappe.conf.get("github_repo_name")

        if not all([github_repo_owner, github_repo_name]):
            frappe.throw("GitHub credentials not found in site_config.json")

        headers = {
            "Authorization": f"token {github_token}",
            "Content-Type": "application/json"
        }

        data = {
            "title": doc.subject,
            "body": f"**From HD Ticket:** [{doc.name}]({doc_link})\n\n**Description:**\n{description}",
        }

        url = f"https://api.github.com/repos/{github_repo_owner}/{github_repo_name}/issues"
        response = requests.post(url, headers=headers, json=data, timeout=10)

        if response.status_code == 201:
            issue_url = response.json().get("html_url")
            doc.db_set('custom_github_issue_url', issue_url)
            return {'status': 'success', 'github_issue_url': issue_url}
        else:
            error_msg = response.json().get("message") or response.text
            frappe.log_error(message=f"GitHub Issue Creation Error: {error_msg}", title="GitHub Integration")
            return {'error': 'GitHub Issue Error', 'message': f"GitHub issue could not be created:\n{error_msg}"}

    except Exception as e:
        frappe.log_error(message=frappe.get_traceback(), title="GitHub Issue Creation Error")
        return {'error': 'GitHub Issue Error', 'message': f"GitHub issue could not be created:\n {str(e)}"}

@frappe.whitelist()
def update_ticket_with_feedback(ticket_id, feedback, action):
    try:
        if not ticket_id or not feedback or not action:
            return {
                "success": False,
                "message": "Missing required parameters"
            }
        
        ticket = frappe.get_doc("HD Ticket", ticket_id)
        user_name = get_fullname(frappe.session.user) or frappe.session.user
        current_time = now()
        
        if action == "close":
            ticket.feedback = feedback.strip()
            ticket.status = "Closed"
            ticket.add_comment("Comment", f"Ticket closed by {user_name}. Feedback: {feedback.strip()}")
            message = "Ticket has been closed successfully with your feedback."
            
        elif action == "reopen":
            current_description = ticket.description or ""
            feedback_section = f"\n\n--- Reopen Feedback ({current_time}) by {user_name} ---\n{feedback.strip()}"
            ticket.description = current_description + feedback_section
            ticket.status = "Open"
            ticket.add_comment("Comment", f"Ticket reopened by {user_name}. Reason: {feedback.strip()}")
            message = "Ticket has been reopened successfully. Your feedback has been added to the description."
            
        else:
            return {
                "success": False,
                "message": "Invalid action specified"
            }
        
        ticket.flags.ignore_mandatory = True
        ticket.save(ignore_permissions=True)
        frappe.db.commit()
        
        return {
            "success": True,
            "message": message
        }
        
    except Exception as e:
        frappe.log_error(message=f"Error in update_ticket_with_feedback: {str(e)}", title="HD Ticket Feedback Update Error")
        return {
            "success": False,
            "message": "An error occurred while updating the ticket"
        }

def get_github_api_token(user=None):
    if not user:
        user = frappe.session.user
    agent_for_user = frappe.db.exists("HD Agent", {"user": user, "is_active": 1})
    if not agent_for_user:
        frappe.msgprint("No active HD Agent found for user")
        return None
    token = get_decrypted_password("HD Agent", agent_for_user, 'github_api_token', raise_exception=True)
    if not token:
        frappe.msgprint("No GitHub API token found for user, please set it in your HD Agent profile. Follow <a href='https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#creating-a-fine-grained-personal-access-token'>this link</a> for more details")
        return None
    return token

@frappe.whitelist()
def get_filtered_processes(doctype_name=None, is_doctype_related="No"):
    """
    Get filtered list of processes based on doctype selection
    
    Args:
        doctype_name: The doctype to filter processes by
        is_doctype_related: Whether the ticket is doctype related ("Yes" or "No")
    
    Returns:
        List of process names
    """
    if is_doctype_related == "Yes" and doctype_name:
        # Get processes that have this doctype in their process_doctypes child table
        processes = frappe.db.sql("""
            SELECT DISTINCT p.name
            FROM `tabProcess` p
            INNER JOIN `tabProcess Doctype` pd ON pd.parent = p.name
            WHERE pd.document_type = %s
            ORDER BY p.name
        """, (doctype_name,), as_dict=True)
        
        process_list = [p.name for p in processes]
        
        # If no processes found, return generic processes
        if not process_list:
            generic_processes = frappe.db.get_all(
                "Process",
                filters={"is_generic": 1},
                pluck="name",
                order_by="name"
            )
            return generic_processes
        
        return process_list
    else:
        # Return all processes if not doctype related
        all_processes = frappe.db.get_all(
            "Process",
            pluck="name",
            order_by="name"
        )
        return all_processes
