import frappe
from frappe.model.document import Document

from one_fm.one_fm.doctype.temporary_access_request.access import enqueue_sync, sync_temporary_access


class TemporaryAccessRequest(Document):
	# The BPMN map submits this document as the approver and changes status with db.set_value.
	# Nothing here may throw, or the map's approval step would error.

	def validate(self):
		self.set_approver()

	def set_approver(self):
		"""Same rule as the BA form script: the employee's own user when they hold "Super User",
		otherwise the user of the Employee they report to. Done here because an Employee usually
		cannot read their manager's Employee record from the browser."""
		if self.docstatus != 0 or not self.employee:
			return
		if self.approver and not self.has_value_changed("employee"):
			return

		user_id, reports_to = frappe.db.get_value("Employee", self.employee, ["user_id", "reports_to"]) or (
			None,
			None,
		)
		if user_id and "Super User" in frappe.get_roles(user_id):
			self.approver = user_id
		elif reports_to:
			self.approver = frappe.db.get_value("Employee", reports_to, "user_id") or self.approver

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
