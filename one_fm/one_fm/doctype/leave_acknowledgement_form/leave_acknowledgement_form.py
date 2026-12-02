# Copyright (c) 2025, ONE FM and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class LeaveAcknowledgementForm(Document):
	# The lifecycle runs on the Processa map "Leave Acknowledgement Lifecycle";
	# the "Activate Acknowledgement" script task sets is_active.
	pass

