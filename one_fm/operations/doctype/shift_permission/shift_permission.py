# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt
from __future__ import unicode_literals
from datetime import datetime
import frappe
from frappe.model.document import Document
from frappe.utils import getdate, get_datetime, format_date, format_time
from frappe.workflow.doctype.workflow_action.workflow_action import apply_workflow
from frappe import _
from frappe.desk.form.assign_to import add
from one_fm.api.notification import create_notification_log, get_employee_user_id
from one_fm.utils import cancel_assignment, has_super_user_role, get_approver, send_push_notification

class PermissionTypeandLogTypeError(frappe.ValidationError):
	pass

class ExistAttendance(frappe.ValidationError):
	pass

class ExistCheckin(frappe.ValidationError):
	pass

class ShiftDetailsMissing(frappe.ValidationError):
	pass

class ShiftPermission(Document):
	def validate(self):
		self.check_shift_details_value()
		self.validate_assigned_shift_date()
		self.validate_arrival_before_shift_end()
		self.validate_date()
		self.validate_record()
		self.validate_approver()
		if self.workflow_state in ['Pending Approver', 'Approved']:
			self.validate_attendance()
		if not self.title:
			self.title = self.emp_name

	def validate_attendance(self):
		if self.workflow_state not in {"Approved"}:
			attendance = frappe.db.exists('Attendance',{'attendance_date': self.date, 'employee': self.employee, 'docstatus': 1})
			if attendance:
				frappe.throw(_('There is an Attendance {0} exists for the Employee {1} on {2}'.format(attendance, self.emp_name, format_date(self.date))), exc=ExistAttendance)

	def on_update(self):
		self.update_shift_assignment_checkin()
		self.assign_to_owner()
		self.queue_push_notification()

	def queue_push_notification(self):
		"""Push the change to the mobile app: the approver when it needs approval,
		the employee when it is approved or rejected.

		Runs from the controller so a decision taken on the desk reaches the app too, and
		only when the state actually changes. Queued after commit so a Firebase failure or a
		slow call never blocks or rolls back the save.
		"""
		if not self.has_value_changed("workflow_state"):
			return

		date = format_date(self.date)
		if self.workflow_state == "Pending Approver":
			recipient = self.shift_supervisor
			title = _("Shift Permission for approval")
			if self.log_type == "IN":
				body = _("{0} asks to arrive late at {1} on {2}.").format(
					self.emp_name, format_time(self.arrival_time), date
				)
			else:
				body = _("{0} asks to leave early at {1} on {2}.").format(
					self.emp_name, format_time(self.leaving_time), date
				)
		elif self.workflow_state in ("Approved", "Rejected"):
			recipient = self.employee
			title = _("Shift Permission {0}").format(_(self.workflow_state))
			body = _("Your Shift Permission for {0} was {1} by {2}.").format(
				date, _(self.workflow_state).lower(), self.approver_name
			)
		else:
			return

		if not recipient:
			return

		frappe.enqueue(
			send_shift_permission_push,
			queue="short",
			enqueue_after_commit=True,
			employee=recipient,
			title=title,
			body=body,
			shift_permission=self.name,
		)

	# This method validates the shift details availability for employee
	def check_shift_details_value(self):
		if not self.assigned_shift or not self.shift or not self.shift_supervisor or not self.shift_type:
			frappe.throw(_("Shift details are missing. Please make sure date is correct."), exc=ShiftDetailsMissing)

	# The approval flow writes the arrival/leaving time onto self.assigned_shift and creates the
	# check-in from it, so a permission pointing at another day's assignment silently corrupts that
	# assignment and leaves the real shift without a check-in. Refuse the mismatch up front.
	def validate_assigned_shift_date(self):
		if not self.assigned_shift or not self.date:
			return

		shift_assignment = frappe.db.get_value(
			"Shift Assignment", self.assigned_shift, ["start_date", "end_date"], as_dict=True
		)
		if not shift_assignment:
			return

		end_date = shift_assignment.end_date or shift_assignment.start_date
		if not (getdate(shift_assignment.start_date) <= getdate(self.date) <= getdate(end_date)):
			frappe.throw(
				_("Shift Assignment {0} does not cover {1}. Please reselect the date so the correct shift is fetched.").format(
					self.assigned_shift, format_date(self.date)
				),
				exc=ShiftDetailsMissing,
			)

	# Approving an IN permission writes the arrival onto the Shift Assignment start and creates the check-in at that
	# time. An arrival after the shift end leaves the start later than the end and the day is marked Absent with no
	# Attendance Check (HD 1999534). This usually means the employee is rostered on the wrong shift.
	def validate_arrival_before_shift_end(self):
		if self.log_type != "IN" or not self.arrival_time or not self.assigned_shift or not self.date:
			return

		end_datetime = frappe.db.get_value("Shift Assignment", self.assigned_shift, "end_datetime")
		if not end_datetime:
			return

		# Same date and time combination the approval uses in update_shift_assignment_checkin
		arrival = get_datetime(f"{getdate(self.date)} {self.arrival_time}")
		end_datetime = get_datetime(end_datetime)
		if arrival >= end_datetime:
			frappe.throw(
				_("The arrival time {0} is after this shift ends at {1}. A late arrival permission cannot cover this; please ask the supervisor to correct the roster.").format(
					format_time(arrival.time()), format_time(end_datetime.time())
				),
				title=_("Arrival After Shift End"),
			)

	# This method validates the permission date and avoid creating permission for previous days
	def validate_date(self):
		if getdate(self.date) < getdate() and frappe.session.user not in ['Administrator'] and self.workflow_state not in {"Approved"}:
			frappe.throw(_("Please note that shift permission can not be created for past date")) if self.is_new() else frappe.throw(_("Please note that shift permission can not be updated to a past date"))

	# This method validates any dublicate permission for the employee on same day
	def validate_record(self):
		date = getdate(self.date).strftime('%d-%m-%Y')
		if self.docstatus==0 and frappe.db.exists("Shift Permission", {
			"employee": self.employee, "date":self.date, "assigned_shift": self.assigned_shift,
			"workflow_state":"Pending Approver", 'name':['!=', self.name], 'log_type': self.log_type
			}):
			frappe.throw(_("{employee} has already applied for permission on {date}.".format(employee=self.emp_name,date=date)))

	# This method will display the mandatory fields for the user
	def set_mandatory_fields(self,field_list):
		mandatory_fields = []
		for fields in field_list:
			for field in fields:
				if not self.get(fields[field]):
					mandatory_fields.append(field)
		if len(mandatory_fields) > 0:
			message= 'Mandatory fields required in Shift Permission<br><br><ul>'
			for mandatory_field in mandatory_fields:
				message += '<li>' + mandatory_field +'</li>'
			message += '</ul>'
			frappe.throw(message, exc=frappe.MandatoryError)

	def after_insert(self):
		if self.log_type == 'IN':
			frappe.msgprint(_("Please ensure checkin once arriving the site!"), alert=True, indicator='orange')
		if self.log_type == 'OUT':
			frappe.msgprint(_("Please ensure checkout before leaving the site!"), alert=True, indicator='orange')

	def send_notification(self):
		date = getdate(self.date).strftime('%d-%m-%Y')
		user = get_employee_user_id(self.shift_supervisor)
		subject = _("{employee} has applied for permission on {date}.".format(employee=self.emp_name, date=date))
		message = _("{employee} has applied for permission on {date}.".format(employee=self.emp_name, date=date))
		create_notification_log(subject, message, [user], self)

	def validate_approver(self):
		if self.workflow_state in ["Approved", "Rejected"]:
			if has_super_user_role(frappe.session.user):
				return
			#if frappe.session.user not in [self.approver_user_id, 'administrator', 'Administrator']:
			#	frappe.throw(_("This document can only be approved/rejected by the approver."))

	def on_submit(self):
		employee_user = frappe.get_value('Employee', self.employee, 'user_id')
		subject = _('Your shift permission {0} has been {1} by {2}'.format(self.name, self.workflow_state, self.approver_name))
		if self.workflow_state == 'Approved':
			if employee_user:
				create_notification_log(subject, subject, [employee_user], self, mobile_notification=1)

		if self.workflow_state == 'Rejected':
			message = False
			if self.log_type == 'IN':
				message = _('Your shift permission has been rejected, Please checkin once you arrive to the site before [half way mark] or your attendance will be marked absent!')
			if self.log_type == 'OUT':
				message = _('Your shift permission has been rejected, Please make sure to checkout!')
			if message and employee_user:
				create_notification_log(subject, message, [employee_user], self, mobile_notification=1)

	def on_cancel(self):
		if getdate(self.date) < getdate():
			frappe.throw(_("Cannot cancel shift permission for a past date."))

		# Revert checkin
		checkins = frappe.get_all("Employee Checkin", filters={"shift_permission": self.name}, fields=["name"])
		for checkin in checkins:
			frappe.delete_doc("Employee Checkin", checkin.name, ignore_permissions=True)

		# Revert shift assignment datetimes
		if self.assigned_shift:
			shift_assignment = frappe.get_doc("Shift Assignment", self.assigned_shift)
			if shift_assignment.shift_type:
				shift_type = frappe.get_value("Shift Type", shift_assignment.shift_type, ["start_time", "end_time"], as_dict=True)

				start_time = shift_type.start_time
				end_time = shift_type.end_time

				# Recalculate start_datetime
				start_datetime = datetime.combine(shift_assignment.start_date, datetime.min.time()) + start_time

				# Recalculate end_datetime, handling midnight crossing
				end_date = shift_assignment.start_date
				if start_time > end_time:
					end_date = frappe.utils.add_days(end_date, 1)
				end_datetime = datetime.combine(end_date, datetime.min.time()) + end_time

				frappe.db.set_value("Shift Assignment", self.assigned_shift, {
					"start_datetime": start_datetime,
					"end_datetime": end_datetime
				})


	def update_shift_assignment_checkin(self) -> None:
		if self.workflow_state == "Approved" and self.get_doc_before_save().workflow_state != "Approved":
			if self.assigned_shift:
				if self.log_type == "IN":
					if self.arrival_time:
						date_str = frappe.utils.get_date_str(self.date)
						arrival_time_str = str(self.arrival_time)
						date_time = datetime.strptime(date_str + " " + arrival_time_str, '%Y-%m-%d %H:%M:%S')
						frappe.db.sql("""
										UPDATE `tabShift Assignment`
										SET start_datetime = %s
										WHERE name = %s
									""", (date_time, self.assigned_shift))
						if frappe.db.exists("Employee Checkin", {"shift_assignment": self.assigned_shift, "log_type": self.log_type}):
							frappe.db.sql("""
											UPDATE `tabEmployee Checkin`
											SET shift_actual_start = %s, late_entry = 0
											WHERE shift_assignment = %s
											AND log_type = %s
										""", (date_time, self.assigned_shift, self.log_type))
						else:
							create_checkin(self)

				else:
					if self.leaving_time:
						date_time = datetime.strptime(
    								getdate(self.date).strftime('%Y-%m-%d') + " " + str(self.leaving_time),
    								'%Y-%m-%d %H:%M:%S'
									)						
						frappe.db.sql("""
										UPDATE `tabShift Assignment`
										SET end_datetime = %s
										WHERE name = %s
									""", (date_time, self.assigned_shift))
						if frappe.db.exists("Employee Checkin", {"shift_assignment": self.assigned_shift, "log_type": self.log_type}):
							frappe.db.sql("""
											UPDATE `tabEmployee Checkin`
											SET shift_actual_end = %s, early_exit = 0
											WHERE shift_assignment = %s
											AND log_type = %s
										""", (date_time, self.assigned_shift, self.log_type))
						else:
							create_checkin(self)

			frappe.db.commit()

	def assign_to_owner(self):
		# Assign back to owner if Shift permission is Returned to Draft state from Pending Approver
		if not self.get("__unsaved"):
			if self.workflow_state == "Draft" and self.get_doc_before_save().workflow_state == "Pending Approver":
				# Remove approver's assignment
				cancel_assignment(self.doctype, self.name, frappe.session.user)

				# Assign back to document owner
				add({
					'doctype': self.doctype,
					'name': self.name,
					'assign_to': [self.owner],
					'description': (_(f"Shift Permission: {self.name} has been returned to Draft. Please check and review."))
				})

			if self.workflow_state == "Pending Approver" and self.get_doc_before_save().workflow_state == "Draft":
				# Remove doc owner's assignment
				cancel_assignment(self.doctype, self.name, self.owner)

def send_shift_permission_push(employee, title, body, shift_permission):
	"""Background job: deliver one Shift Permission push that opens the request when tapped.
	Failures are logged, not raised."""
	try:
		send_push_notification(employee, title, body, data={"url": f"/app/shift-permission/{shift_permission}"})
	except Exception:
		frappe.log_error(title="Shift Permission Push", message=frappe.get_traceback())


@frappe.whitelist()
def fetch_approver(employee, date=None):
	if employee:
		filters={"employee":employee}
		if date:
			filters["start_date"] = getdate(date)
		employee_shift = frappe.get_list(
			"Shift Assignment",
			fields=["name", "shift", "shift_type"],
			filters=filters,
			order_by='creation desc',
			limit_page_length=1
		)
		if employee_shift and len(employee_shift) > 0:
			approver = get_approver(employee)
			return {
				'shift_assignment':employee_shift[0].name,
				'approver':approver,
				'shift':employee_shift[0].shift,
				'shift_type':employee_shift[0].shift_type
			}

	frappe.throw("No shift assigned to {employee}".format(employee=employee))


# approve open shift permission before marking attendance
def approve_open_shift_permission(start_date, end_date):
	try:
		shift_permissions = frappe.db.sql(f"""
			SELECT sp.name FROM `tabShift Permission` sp JOIN `tabShift Assignment` sa
			ON sa.name=sp.assigned_shift
			WHERE sa.start_date ='{start_date}' and sa.end_date <='{end_date}'
			AND sa.is_replaced = 0
			AND sp.workflow_state='Pending Approver' AND sp.docstatus=0
		""", as_dict=1)
		# apply workflow
		error_list = """"""
		for i in shift_permissions:
			try:
				shift_permission = frappe.get_doc("Shift Permission", i.name)
				apply_workflow(shift_permission, 'Approve')
			except Exception as e:
				error_list += str(e)+'\n\n'
		if error_list:frappe.log_error(message=error_list, title='Shift Permission')
	except Exception as e:
		frappe.log_error(message=frappe.get_traceback(), title='Shift Permission')

def create_checkin(shift_permission):
	# create checkin from shift permission
	shift_assignment = frappe.get_doc("Shift Assignment", shift_permission.assigned_shift)
	start_time = shift_assignment.start_datetime
	end_time = shift_assignment.end_datetime

	#get the last checkin log ordered by time.
	log = frappe.db.sql(f""" SELECT * FROM `tabEmployee Checkin`
						WHERE employee='{shift_permission.employee}'
						AND time between '{start_time}' AND '{end_time}'
						ORDER BY time DESC LIMIT 1;
	""",as_dict=1)
	#If log exists and the last checkin log type is same as the shift permission logtype,
	# create checkin log opposite to it.
	if log and log[0].log_type == shift_permission.log_type:
		ec = frappe.new_doc('Employee Checkin')
		ec.employee = shift_permission.employee
		ec.log_type = "IN" if shift_permission.log_type == "OUT" else "OUT"
		ec.skip_auto_attendance = 0
		ec.time = log[0].time
		ec.date = shift_assignment.start_date if shift_permission.log_type=='OUT' else shift_assignment.end_datetime
		ec.early_exit = 0
		ec.late_entry = 0
		ec.flags.ignore_validate = True
		ec.save(ignore_permissions=True)
		frappe.db.commit()

	if not frappe.db.exists("Employee Checkin", {
		'shift_permission':shift_permission.name
		}):
		if not shift_permission.workflow_state == 'Approved':
			shift_permission.db_set('workflow_state', "Approved")
			shift_permission.db_set("docstatus", 1)
			shift_permission.reload()
			frappe.db.commit()
		# Get shift details for the employee shift_assignment = frappe.get_doc("Shift Assignment", shift_permission.assigned_shift)
		employee_checkin = frappe.new_doc('Employee Checkin')
		employee_checkin.employee = shift_permission.employee
		employee_checkin.log_type = shift_permission.log_type
		employee_checkin.time = shift_assignment.start_datetime if shift_permission.log_type == "IN" else shift_assignment.end_datetime
		employee_checkin.date = shift_assignment.start_date if shift_permission.log_type=='IN' else shift_assignment.end_datetime
		employee_checkin.skip_auto_attendance = 0
		employee_checkin.shift_assignment = shift_permission.assigned_shift
		employee_checkin.shift_permission = shift_permission.name
		employee_checkin.operations_shift = shift_assignment.shift
		employee_checkin.shift_type = shift_assignment.shift_type
		employee_checkin.shift_actual_start = shift_assignment.start_datetime
		employee_checkin.shift_actual_end = shift_assignment.end_datetime
		employee_checkin.actual_time = shift_assignment.start_datetime if employee_checkin.log_type == "IN" else shift_assignment.end_datetime
		# Back-dated during the insert itself (see EmployeeCheckinOverride.before_insert), not with
		# db_set afterwards: after_insert commits and queues after_insert_background, which updates
		# this same row from a worker, and a later db_set re-reads the row FOR UPDATE and fails with
		# "Record has changed since last read" (MariaDB 1020) whenever the worker gets there first.
		employee_checkin.flags.backdated_creation = str(shift_assignment.start_datetime)+'.000000' if employee_checkin.log_type == "IN" else str(shift_assignment.end_datetime)+'.999999'
		employee_checkin.flags.ignore_validate = True
		employee_checkin.save(ignore_permissions=True)
		frappe.db.commit()
