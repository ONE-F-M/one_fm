import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, getdate, today

from one_fm.one_fm.doctype.temporary_access_request.access import enqueue_sync, sync_temporary_access

MAX_VALID_DAYS = 30  # same limit as the form script


class TemporaryAccessRequest(Document):
	# The BPMN map submits this document as the approver and changes status with db.set_value.
	# Nothing the map's saves reach may throw, or its approval step would error.
	#
	# The Employee role can create, write and submit a TAR, and an approved, submitted TAR grants
	# read access. So the fields that decide the grant are never taken from the client:
	# - status: only the map changes it (db.set_value); every save keeps the stored value.
	# - approver: the map assigns the approval task to this field, so it is always recomputed.
	# - valid_till: the form's 30-day limit is enforced here too.

	def validate(self):
		self.keep_status()
		self.lock_request_under_approval()
		self.set_approver()
		self.validate_valid_till()

	def before_update_after_submit(self):
		self.keep_status()

	def keep_status(self):
		"""A save (form, mobile or REST) can never change status; a new TAR always starts Pending."""
		stored = frappe.db.get_value(self.doctype, self.name, "status") if not self.is_new() else None
		self.status = stored or "Pending"

	def lock_request_under_approval(self):
		"""While the approver decides, the requester must not change what is being approved. The
		map lets the Employee role edit in Pending Approval (so the approver can write a rejection
		note), so the fields that decide the grant are locked here. Revising after a rejection
		happens in another state and is not affected."""
		if self.is_new() or self.docstatus != 0:
			return
		before = self.get_doc_before_save()
		if not before or before.workflow_state != "Pending Approval":
			return

		def items(doc):
			return sorted((d.document_type, d.document_name) for d in doc.temporary_access_request_item)

		if (
			before.employee != self.employee
			or getdate(before.valid_till) != getdate(self.valid_till)
			or items(before) != items(self)
		):
			frappe.throw(
				_("Employee, Valid Till and the documents cannot be changed while the request is pending approval.")
			)

	def set_approver(self):
		"""Same rule as the BA form script: the employee's own user when they hold "Super User",
		otherwise the user of the Employee they report to. Done here because an Employee usually
		cannot read their manager's Employee record from the browser, and so that a requester can
		never name their own approver."""
		if self.docstatus != 0 or not self.employee:
			return

		user_id, reports_to = frappe.db.get_value("Employee", self.employee, ["user_id", "reports_to"]) or (
			None,
			None,
		)
		if user_id and "Super User" in frappe.get_roles(user_id):
			self.approver = user_id
		elif reports_to:
			self.approver = frappe.db.get_value("Employee", reports_to, "user_id")
		else:
			self.approver = None

	def validate_valid_till(self):
		"""Checked only when the date is set or changed on a draft, so the map's own saves of an
		unchanged draft never fail on it."""
		if self.docstatus != 0 or not self.valid_till or not self.has_value_changed("valid_till"):
			return
		if getdate(self.valid_till) < getdate(today()):
			frappe.throw(_("Valid Till cannot be in the past."))
		if getdate(self.valid_till) > getdate(add_days(today(), MAX_VALID_DAYS)):
			frappe.throw(_("Valid Till cannot be more than {0} days from today.").format(MAX_VALID_DAYS))

	def get_requester_user(self) -> str | None:
		return frappe.db.get_value("Employee", self.employee, "user_id") if self.employee else None

	def on_submit(self):
		enqueue_sync([self.get_requester_user()])

	def on_update_after_submit(self):
		enqueue_sync([self.get_requester_user()])

	def on_cancel(self):
		enqueue_sync([self.get_requester_user()])

	def on_trash(self):
		# The item rows, and with them the record of which DocShares this TAR created, are deleted
		# with the document, so remove the grants now rather than in a later job.
		docshares = [d.granted_docshare for d in self.temporary_access_request_item if d.granted_docshare]
		if not docshares:
			return
		users = frappe.get_all("DocShare", filters={"name": ["in", docshares]}, pluck="user", distinct=True)
		if users:
			# Runs inside the user's delete: no lock, no commit. It only revokes, so it cannot race
			# into a duplicate share.
			sync_temporary_access(users, serialize=False)
