import frappe
from frappe.email.doctype.email_queue.email_queue import send_now


FLUSH_JOB_ID = "one_fm_flush_email_queue"


def _force_send_email(name=None):
	"""Flush the whole pending email queue from a background job.

	Previously this sent one named queue row per job. With one job per mail,
	a notification burst (e.g. the 12:15 Roster Day Off Checker run, which
	creates several hundred assignments in a couple of minutes) opened a fresh
	authenticated SMTP connection per mail, dozens per minute from one IP. The
	outgoing relay throttles that and drops the connections, which surfaces as
	"Invalid Outgoing Mail Server or Port: Connection unexpectedly closed" and,
	after three retries, as permanently lost mail.

	``frappe.email.queue.flush`` instead walks the pending batch sequentially
	through a single reused SMTP session (the Email Account doc is cached, so
	its ``_smtp_server_instance`` is shared for the whole batch) and aborts the
	batch once failures pass its own threshold rather than hammering on. It
	needs no permission gate: like the scheduler, it calls ``EmailQueue.send()``
	directly rather than the whitelisted ``send_now``.

	``name`` is accepted and ignored so that jobs already queued with the old
	signature still run after a deploy.
	"""
	from frappe.email.queue import flush

	flush()


def after_insert(doc, event):
	"""
	1. Inject AMP HTML into the email MIME if ``frappe.flags.amp_html`` is set.
	2. Ask for an immediate queue flush if the recipients are not more than 19
	   records, so transactional mail does not wait for the scheduler's minute
	   tick. Bulk mail (20+ recipients) is left to the scheduler, as before.
	"""
	# ── AMP Injection ─────────────────────────────────────────────────
	# Grab the AMP content set by processa's compose_and_send_task_email
	# or dispatchers.dispatch_email before the force-send fires.
	amp_html = getattr(frappe.flags, "amp_html", None)
	frappe.flags.amp_html = None  # Always clear — even if falsy (e.g. empty string)
	if amp_html:
		try:
			_inject_amp_into_message(doc, amp_html)
		except Exception:
			frappe.log_error(
				title="AMP: Failed to inject AMP part into email",
				message=frappe.get_traceback(),
			)

	# ── Immediate flush for small queues ──────────────────────────────
	found = True
	if len(doc.recipients) >= 20:
		found = False
	if found:
		# Enqueue it safely in the background rather than blocking the main transaction.
		# Deduplicated on a fixed job id: a burst of inserts asks for one flush, not
		# one job (and one SMTP connection) per mail. Whatever is pending when the
		# flush runs goes out in that same batch, so delivery stays immediate.
		frappe.enqueue(
			_force_send_email,
			queue="short",
			# A flush walks up to email_queue_batch_size (500 by default) rows in
			# one job, so give it more than the 300s the short queue assumes. A
			# timeout here would not lose mail (sent rows are marked Sent, the row
			# left in "Sending" is reset by frappe's retry_sending_emails, the rest
			# stay pending), but it would delay the tail of a large batch.
			timeout=900,
			job_id=FLUSH_JOB_ID,
			deduplicate=True,
			now=frappe.flags.in_test,
			enqueue_after_commit=True
		)

def flush_emails():
    """
    This function flush emails not sent in queue
    :return:
    """
    delete_eid_emails()
    emails_in_queue = frappe.get_list('Email Queue', filters={'status': 'Not Sent'})
    for row in emails_in_queue:
        try:send_now(name=row.name)
        except:pass
    frappe.db.commit()

def delete_eid_emails():
    """
    This function delete emails sent to employee ID
    :return:
    """
    frappe.db.sql("""
        DELETE FROM `tabEmail Queue`
        WHERE name IN (SELECT e.name FROM `tabEmail Queue` e JOIN `tabEmail Queue Recipient` r
        ON r.parent=e.name WHERE r.recipient LIKE '2%');
    """)


RELAY_DROP_ERROR = "Connection unexpectedly closed"
RELAY_DROP_WINDOW_HOURS = 6
RELAY_DROP_COOL_OFF_MINUTES = 30


def requeue_relay_dropped_emails():
	"""Put emails lost to a dropped SMTP relay connection back in the queue.

	Frappe gives up on a row after ``email_retry_limit`` attempts and leaves it in
	status Error for good. When the relay closes every connection for 30-45
	minutes, every attempt fails with "Connection unexpectedly closed" and the
	mail is lost. Once the block has cleared, reset such rows to Not Sent so the
	normal scheduler flush sends them. Recipients already delivered are marked
	Sent on the Email Queue Recipient rows and are skipped by ``send()``.

	Only rows created in the last 6 hours qualify (about 6 hourly retries at most)
	and only rows untouched for 30+ minutes (gives the block time to clear).
	The ``error`` field is left as it is. Hourly scheduler job; no manual commit,
	because the background job runner commits once the job finishes.
	"""
	from frappe.utils import add_to_date, now_datetime

	now = now_datetime()
	created_after = add_to_date(now, hours=-RELAY_DROP_WINDOW_HOURS)
	modified_before = add_to_date(now, minutes=-RELAY_DROP_COOL_OFF_MINUTES)

	email_queue = frappe.qb.DocType("Email Queue")
	names = (
		frappe.qb.from_(email_queue)
		.select(email_queue.name)
		.where(email_queue.status == "Error")
		.where(email_queue.error.like(f"%{RELAY_DROP_ERROR}%"))
		.where(email_queue.creation >= created_after)
		.where(email_queue.modified < modified_before)
	).run(pluck="name")

	if not names:
		return

	(
		frappe.qb.update(email_queue)
		.set(email_queue.status, "Not Sent")
		.set(email_queue.retry, 0)
		.where(email_queue.name.isin(names))
		.where(email_queue.status == "Error")
	).run()


def report_relay_dropped_emails():
	"""Write one Error Log summarising yesterday's relay-drop emails.

	Counts yesterday's rows with the relay-drop error that were recovered
	(status Sent) and that are still failed (status Error). Nothing is written
	when both are zero. Daily scheduler job.
	"""
	from frappe.query_builder.functions import Count
	from frappe.utils import add_days, get_datetime, today

	yesterday = add_days(today(), -1)
	day_start = get_datetime(yesterday)
	day_end = get_datetime(today())

	email_queue = frappe.qb.DocType("Email Queue")
	rows = (
		frappe.qb.from_(email_queue)
		.select(email_queue.status, Count(email_queue.name).as_("total"))
		.where(email_queue.error.like(f"%{RELAY_DROP_ERROR}%"))
		.where(email_queue.creation >= day_start)
		.where(email_queue.creation < day_end)
		.where(email_queue.status.isin(["Sent", "Error"]))
		.groupby(email_queue.status)
	).run(as_dict=True)

	counts = {row["status"]: row["total"] for row in rows}
	recovered = counts.get("Sent", 0)
	still_failed = counts.get("Error", 0)

	if recovered + still_failed <= 0:
		return

	frappe.log_error(
		title=f"Email relay drop summary {yesterday}",
		message=(
			f"Emails created on {yesterday} that hit '{RELAY_DROP_ERROR}':\n"
			f"Recovered (status Sent): {recovered}\n"
			f"Still failed (status Error): {still_failed}"
		),
	)


# ─── AMP MIME Helpers ─────────────────────────────────────────────────────────

def _inject_amp_into_message(doc, amp_html):
	"""Parse the serialized MIME, inject text/x-amp-html, re-serialize.

	The text/x-amp-html part is inserted between text/plain and text/html
	inside the multipart/alternative container, per the AMP for Email spec.
	Also stores the AMP HTML in the ``amp_html`` custom field for audit.
	"""
	from email import policy
	from email.parser import Parser
	from email.mime.text import MIMEText

	msg = Parser(policy=policy.SMTP).parsestr(doc.message)

	# Find the multipart/alternative container
	alt = _find_alternative(msg)
	if not alt:
		return

	amp_part = MIMEText(amp_html, "x-amp-html", "utf-8", policy=policy.SMTP)

	# Current parts: [text/plain, text/html (or multipart/related)]
	# Target order:  [text/plain, text/x-amp-html, text/html]
	parts = alt.get_payload()
	if len(parts) >= 2:
		html_part = parts.pop()          # detach HTML (last part)
		alt.attach(amp_part)             # add AMP
		alt.attach(html_part)            # re-add HTML last
	else:
		alt.attach(amp_part)             # fallback: just append

	# Update both message and amp_html in a single DB call
	update_fields = {"message": msg.as_string()}
	if doc.meta.has_field("amp_html"):
		update_fields["amp_html"] = amp_html

	doc.message = update_fields["message"]
	if "amp_html" in update_fields:
		doc.amp_html = amp_html

	frappe.db.set_value("Email Queue", doc.name, update_fields, update_modified=False)


def _find_alternative(msg):
	"""Walk the MIME tree to find the multipart/alternative part."""
	if msg.get_content_type() == "multipart/alternative":
		return msg
	if msg.is_multipart():
		for part in msg.get_payload():
			found = _find_alternative(part)
			if found:
				return found
	return None

