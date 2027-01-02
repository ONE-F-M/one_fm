import frappe
from frappe import _
from hrms.hr.doctype.employee_checkin.employee_checkin import EmployeeCheckin

from one_fm.one_fm.processa_rules import site_rules

SAVE_RULES = "Employee Checkin - Save Rules"


class EmployeeCheckinOverride(EmployeeCheckin):
	"""The check-in and check-out rules are in the Server Script SAVE_RULES, which the process owner edits."""

	@frappe.whitelist()
	def fetch_shift(self):
		"""The shift comes from the save rules; HRMS must not replace it."""

	def before_insert(self):
		# Frappe stamps creation just before this; a check-in made for a past shift keeps the shift time.
		if self.flags.backdated_creation:
			self.creation = self.flags.backdated_creation
		try:
			self.run_save_rule("before_insert")
		except frappe.ValidationError:
			raise
		except Exception:
			frappe.log_error(title="Employee Checkin shift details", defer_insert=True)

	def validate(self):
		try:
			self.run_save_rule("validate")
		except frappe.ValidationError:
			raise
		except Exception:
			frappe.log_error(title="Employee Checkin Validation", defer_insert=True)
			self.refuse()
		self.set_geolocation()

	def after_insert(self):
		# The map starts in a background job, so the mobile app does not wait for it.
		self.flags.queued_before = frappe.flags.bpmn_queue_document_starts
		frappe.flags.bpmn_queue_document_starts = True
		self.flags.pop("save_rules", None)

	def on_update(self):
		if "queued_before" in self.flags:
			frappe.flags.bpmn_queue_document_starts = self.flags.pop("queued_before")
		self.flags.pop("save_rules", None)

	def run_save_rule(self, name):
		# One load serves both calls of an insert. It is dropped after the save, as functions cannot be pickled.
		self.flags.save_rules = self.flags.save_rules or self.load_save_rules()
		self.flags.save_rules[name](self)

	def load_save_rules(self):
		try:
			rules = site_rules(SAVE_RULES)
		except frappe.ValidationError:
			# The script check refused the script and logged why.
			rules = None
		return rules or self.refuse()

	def refuse(self):
		frappe.throw(_("The check-in could not be saved. Please contact support."))
