# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_url
from one_fm.processor import sendemail


class GPLetterRequest(Document):
    def validate(self):
        self.generate_pid()

    def generate_pid(self):
        if not self.pid :
            self.pid = frappe.generate_hash(length=30)


    def generate_new_pid(self):
        self.pid = frappe.generate_hash(length=30)


    def get_page_link(self):
        return get_url("/gp_letter_request?pid=" + self.pid)

    def send_travel_agent_email(self):
        page_link = self.get_page_link()
        msg = frappe.render_template('one_fm/templates/emails/gp_letter_request.html', context={"page_link": page_link})
        sender = frappe.get_value("Email Account", filters = {"default_outgoing": 1}, fieldname = "email_id") or None
        recipient = 'develop@one-fm.com'
        sendemail(sender=sender, recipients= recipient,
            content=msg, subject="Employment Details", delayed=False)
        self.db_set("sent_date", frappe.utils.now())
