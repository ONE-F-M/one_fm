from string import Template
from calendar import month, monthrange
from erpnext.crm.utils import get_open_todos
from datetime import datetime, timedelta
from frappe import enqueue
import frappe, erpnext
from frappe import _
from frappe.model.workflow import apply_workflow
from frappe.utils import (
	now_datetime,nowtime, cstr, getdate, get_datetime, cint, add_to_date, today, add_days, now, get_url_to_form
)
from one_fm.api.doc_events import get_employee_user_id
from hrms.payroll.doctype.payroll_entry.payroll_entry import get_end_date
from one_fm.utils import (
	mark_attendance, get_holiday_today, production_domain, get_today_leaves, get_salary_amount,
	get_leave_payment_breakdown
)
from one_fm.utils import get_current_shift, cancel_assignment
from one_fm.processor import sendemail
from one_fm.operations.doctype.employee_schedule.employee_schedule import worked_shift_sql
from one_fm.api.api import push_notification_for_checkin, push_notification_rest_api_for_checkin
from hrms.hr.utils import get_holidays_for_employee

class DeltaTemplate(Template):
	delimiter = "%"

def strfdelta(tdelta, fmt):
	d = {"D": tdelta.days}
	hours, rem = divmod(tdelta.seconds, 3600)
	minutes, seconds = divmod(rem, 60)
	d["H"] = '{:02d}'.format(hours)
	d["M"] = '{:02d}'.format(minutes)
	d["S"] = '{:02d}'.format(seconds)
	t = DeltaTemplate(fmt)
	return t.substitute(**d)

@frappe.whitelist()
def send_checkin_hourly_reminder():
	now_time = now_datetime().strftime("%Y-%m-%d %H:%M")
	shifts_list = get_active_shifts(now_time)

	title = "Hourly Reminder"
	category = "Attendance"
	#Send notifications to employees assigned to a shift for hourly checkin
	for shift in shifts_list:
		if strfdelta(shift.start_time, '%H:%M:%S') != cstr(get_datetime(now_time).time()) and strfdelta(shift.end_time, '%H:%M:%S') != cstr(get_datetime(now_time).time()):
			date = getdate() if shift.start_time < shift.end_time else (getdate() - timedelta(days=1))
			recipients = frappe.db.sql("""
				SELECT DISTINCT emp.user_id FROM `tabShift Assignment` tSA, `tabEmployee` emp
				WHERE
			  		tSA.employee = emp.name
				AND tSA.start_date='{date}'
				AND tSA.shift_type='{shift_type}'
				AND tSA.docstatus=1
			""".format(date=cstr(date), shift_type=shift.name), as_list=1)
			recipients = [recipient[0] for recipient in recipients if recipient[0]]

			subject = _("Hourly Reminder: Please checkin")
			message = _('<a class="btn btn-warning" href="https://mobile.one-fm.com/app/employee-checkin">Hourly Check In</a>')
			send_notification(title, subject, message, category, recipients)

def checkin_checkout_initial_reminder():
	"""
	This function sends a push notification to users to remind them to checkin/checkout at the start/end time of their shift.
	"""
	try:
		if not frappe.db.get_single_value('HR and Payroll Additional Settings', 'remind_employee_checkin_checkout') and not production_domain():
			return

		# Get current date and time
		now_time = now_datetime().strftime("%Y-%m-%d %H:%M")

		# Get list of active shifts
		shifts_list = get_active_shifts(now_time)

		frappe.enqueue(schedule_initial_reminder, shifts_list=shifts_list, now_time=now_time, is_async=True, queue='long')

	except Exception as error:
		frappe.log_error(message=str(error), title='Checkin/checkout initial reminder failed')

def schedule_initial_reminder(shifts_list, now_time):
	notification_title = _("Checkin/Checkout reminder")
	notification_subject_in = _("Don't forget to Checkin!")
	notification_subject_out = _("Don't forget to CheckOut!")

	for shift in shifts_list:
		date = getdate()
		if shift.start_time < shift.end_time and nowtime() < cstr(shift.start_time):
			date = getdate() - timedelta(days=1)

		# Current time == shift start time => Checkin
		if strfdelta(shift.start_time, '%H:%M:%S') == cstr((get_datetime(now_time)).time()):
			recipients = checkin_checkout_query(date=cstr(date), shift_type=shift.name, log_type="IN")
			if len(recipients) > 0:
				notify_checkin_checkout_final_reminder(recipients=recipients,log_type="IN", notification_title= notification_title, notification_subject=notification_subject_in)

		# current time == shift end time => Checkout
		if strfdelta(shift.end_time, '%H:%M:%S') == cstr((get_datetime(now_time)).time()):
			recipients = checkin_checkout_query(date=cstr(date), shift_type=shift.name, log_type="OUT")

			if len(recipients) > 0:
				notify_checkin_checkout_final_reminder(recipients=recipients,log_type="OUT", notification_title= notification_title, notification_subject=notification_subject_out)

def checkin_checkout_final_reminder():
	"""
	This function sends a final notification to users to remind them to checkin/checkout.
	"""
	try:
		if not frappe.db.get_single_value('HR and Payroll Additional Settings', 'remind_employee_checkin_checkout') and not production_domain():
			return

		now_time = now_datetime().strftime("%Y-%m-%d %H:%M")
		shifts_list = get_active_shifts(now_time)

		#Send final reminder to checkin or checkout to employees who have not even after shift has ended
		frappe.enqueue(schedule_final_notification, shifts_list=shifts_list, now_time=now_time, is_async=True, queue='long')
	except Exception as error:
		frappe.log_error(message=str(error), title='Checkin/checkout final reminder failed')

def schedule_final_notification(shifts_list, now_time):
	notification_title = _("Final Reminder")
	notification_subject_in =  _("Please checkin within the next 3 hours or you will be marked absent.")
	notification_subject_out =  _("Please checkout in the next five minutes.")


	for shift in shifts_list:
		date = getdate()
		if shift.start_time < shift.end_time and nowtime() < cstr(shift.start_time):
			date = getdate() - timedelta(days=1)
		# shift_start is equal to now time - notification reminder in mins
		# Employee won't receive checkin notification when accepted Arrive Late shift permission is present
		if (strfdelta(shift.start_time, '%H:%M:%S') == cstr((get_datetime(now_time) - timedelta(minutes=cint(shift.notification_reminder_after_shift_start))).time())) or (shift.has_split_shift == 1 and strfdelta(shift.second_shift_start_time, '%H:%M:%S') == cstr((get_datetime(now_time) - timedelta(minutes=cint(shift.notification_reminder_after_shift_start))).time())):
			recipients = checkin_checkout_query(date=cstr(date), shift_type=shift.name, log_type="IN")

			if len(recipients) > 0:
				notify_checkin_checkout_final_reminder(recipients=recipients,log_type="IN", notification_title= notification_title, notification_subject=notification_subject_in, is_after_grace_checkin=1)

		# shift_end is equal to now time - notification reminder in mins
		# Employee won't receive checkout notification when accepted Leave Early shift permission is present
		if (strfdelta(shift.end_time, '%H:%M:%S') == cstr((get_datetime(now_time)- timedelta(minutes=cint(shift.notification_reminder_after_shift_end))).time())) or (shift.has_split_shift == 1 and strfdelta(shift.first_shift_end_time, '%H:%M:%S') == cstr((get_datetime(now_time) - timedelta(minutes=cint(shift.notification_reminder_after_shift_end))).time())):
			recipients = checkin_checkout_query(date=cstr(date), shift_type=shift.name, log_type="OUT")

			if len(recipients) > 0:
				notify_checkin_checkout_final_reminder(recipients=recipients, log_type="OUT", notification_title=notification_title, notification_subject=notification_subject_out)

#This function is the combination of two types of notification, email/log notifcation and push notification
@frappe.whitelist()
def notify_checkin_checkout_final_reminder(recipients: list, log_type: str, notification_title: str, notification_subject: str, is_after_grace_checkin: int = 0):
	"""
	params:
	recipients: Dictionary consist of user ID and Emplloyee ID eg: [{'user_id': 's.shaikh@armor-services.com', 'name': 'HR-EMP-00001'}]
	log_type: In or Out
	"""
	#defining the subject and message
	notification_category = "Attendance"

	checkin_message_body = """
					<a class="btn btn-success" href="https://mobile.one-fm.com/app/employee-checkin">Check In</a>&nbsp;
					<br/>
					Submit a Shift Permission if you are planing to arrive late or forgot to checkin
					<a class="btn btn-primary" href="/app/shift-permission/new-shift-permission-1?log_type=IN&&permission_type=Arrive Late">Submit Shift Permission</a>&nbsp;
					<br/>
					Submit a Employee Checkin Issue if there are issues in checkin
					<a class="btn btn-secondary" href="/app/employee-checkin-issue/new-employee-checkin-issue-1?log_type=IN">Submit Employee Checkin Issue</a>&nbsp;
					<br/>
					<h3>{0}</h3>
					"""
	checkin_message = _(checkin_message_body.format("DON'T FORGET TO CHECKIN"))

	if is_after_grace_checkin:
		checkin_message = _(checkin_message_body.format("IF YOU DO NOT CHECK-IN WITHIN THE NEXT 3 HOURS, YOU WOULD BE MARKED AS ABSENT"))

	checkout_message = _("""<a class="btn btn-danger" href="https://mobile.one-fm.com/app/employee-checkin">Check Out</a>
		<br/>
		Submit a Shift Permission if you are planing to leave early or forget to checkout
		<a class="btn btn-primary" href="/app/shift-permission/new-shift-permission-1?log_type=OUT&&permission_type=Leave Early"">Submit Shift Permission</a>&nbsp;
		<br/>
		Submit a Employee Checkin Issue if there are issues in checkout
		<a class="btn btn-secondary" href="/app/employee-checkin-issue/new-employee-checkin-issue-1?log_type=OUT">Submit Employee Checkin Issue</a>&nbsp;""")

	user_id_list = []

	#eg: recipient: {'user_id': 's.shaikh@armor-services.com', 'name': 'HR-EMP-00001'}
	for recipient in recipients:
		# Append the list of user ID to send notification through email.
		user_id_list.append(recipient.user_id)

		# Get Employee ID and User Role for the given recipient
		employee_id = recipient.name
		user_roles = frappe.get_roles(recipient.user_id)

		#cutomizing buttons according to log type.
		# check if employee yet to have record for attendance
		if log_type=="IN":
			#arrive late button is true only if the employee has the user role "Head Office Employee".
			if "Head Office Employee" in user_roles:
				push_notification_rest_api_for_checkin(employee_id, notification_title, notification_subject, checkin=True,arriveLate=True,checkout=False)
			else:
				push_notification_rest_api_for_checkin(employee_id, notification_title, notification_subject, checkin=True,arriveLate=False,checkout=False)
		if log_type=="OUT":
			push_notification_rest_api_for_checkin(employee_id, notification_title, notification_subject, checkin=False,arriveLate=False,checkout=True)


	# send notification mail to list of employee using user_id
	if log_type == "IN":
		send_notification(notification_title, notification_subject, checkin_message,notification_category,user_id_list)
	elif log_type == "OUT":
		send_notification(notification_title, notification_subject, checkout_message, notification_category, user_id_list)

@frappe.whitelist()
def checkin_checkout_supervisor_reminder():
	if not frappe.db.get_single_value('HR and Payroll Additional Settings', 'remind_employee_checkin_checkout') and not production_domain():
		return

	now_time = now_datetime().strftime("%Y-%m-%d %H:%M")
	today_datetime = today()
	shifts_list = get_active_shifts(now_time)

	for shift in shifts_list:
		"""
			Send notification to supervisor of those who haven't checked in and don't have accepted shift permission
			with permission type Arrive Late/Forget to Checkin/Checkin Issue
		"""
		frappe.enqueue(supervisor_reminder,shift = shift,today_datetime = today_datetime ,now_time=now_time, is_async=True, queue='long')


def supervisor_reminder(shift, today_datetime, now_time):
	title = "Checkin Report"
	category = "Attendance"
	date = getdate()
	if shift.start_time < shift.end_time and nowtime() < cstr(shift.start_time):
		date = getdate() - timedelta(days=1)


	if (strfdelta(shift.start_time, '%H:%M:%S') == cstr((get_datetime(now_time) - timedelta(minutes=cint(shift.supervisor_reminder_shift_start))).time())) or (shift.has_split_shift == 1 and strfdelta(shift.second_shift_start_time, '%H:%M:%S') == cstr((get_datetime(now_time) - timedelta(minutes=cint(shift.supervisor_reminder_shift_start))).time())):
		checkin_time = today_datetime + " " + strfdelta(shift.start_time, '%H:%M:%S')
		recipients = checkin_checkout_query(date=cstr(date), shift_type=shift.name, log_type="IN")

		if len(recipients) > 0:
			for recipient in recipients:
				action_user, Role = get_action_user(recipient.name,recipient.shift)
				#for_user = get_employee_user_id(recipient.reports_to) if get_employee_user_id(recipient.reports_to) else get_notification_user(op_shift)
				subject = _("{employee} has not checked in yet.".format(employee=recipient.employee_name))
				action_message = _("""
				<b>Operations Site:</b> {site} <br/>
				<b>Operations Shift:</b> {shift_type} <br/>
				<b>Shift Start:</b> {shift_start} <br/>
				<b>Shift End:</b> {shift_end}
				<br/><br/>
				Submit a Shift Permission for the employee to give an excuse and not need to penalize
				<a class="btn btn-primary" href="/app/shift-permission/new-shift-permission-1">Submit Shift Permission</a>&nbsp;
				<br/><br/>
				Issue penalty for the employee
				<a class='btn btn-primary btn-danger no-punch-in' id='{employee}_{date}_{shift}' href="/app/penalty-issuance/new-penalty-issuance-1">Issue Penalty</a>
				""").format(site=recipient.site, shift_type=recipient.shift_type, shift_start=recipient.start_datetime, shift_end=recipient.end_datetime, shift=recipient.shift, date=cstr(now_time), employee=recipient.name, time=checkin_time)
				if action_user is not None:
					send_notification(title, subject, action_message, category, [action_user])

				notify_message = _("""Note that {employee} from Shift {shift} has Not Checked in yet.""").format(employee=recipient.employee_name, shift=recipient.shift)
				if Role:
					notify_user = get_notification_user(recipient.name,recipient.shift, Role)
					if notify_user is not None:
						send_notification(title, subject, notify_message, category, notify_user)

	"""
		Send notification to supervisor of those who haven't checked in and don't have accepted shift permission
		with permission type Leave Early/Forget to Checkout/Checkout Issue
	"""
	if (strfdelta(shift.end_time, '%H:%M:%S') == cstr((get_datetime(now_time) - timedelta(minutes=cint(shift.supervisor_reminder_start_ends))).time())) or (shift.has_split_shift == 1 and strfdelta(shift.first_shift_end_time, '%H:%M:%S') == cstr((get_datetime(now_time) - timedelta(minutes=cint(shift.supervisor_reminder_end_start))).time())):
		checkout_time = today_datetime + " " + strfdelta(shift.end_time, '%H:%M:%S')

		recipients = recipients = checkin_checkout_query(date=cstr(date), shift_type=shift.name, log_type="OUT")

		if len(recipients) > 0:
			for recipient in recipients:
				action_user, Role = get_action_user(recipient.name,recipient.shift)
				#for_user = get_employee_user_id(recipient.reports_to) if get_employee_user_id(recipient.reports_to) else get_notification_user(op_shift)
				subject = _('{employee} has not checked out yet.'.format(employee=recipient.employee_name))
				action_message = _("""
					<b>Operations Site:</b> {site} <br/>
					<b>Operations Shift:</b> {shift_type} <br/>
					<b>Shift Start:</b> {shift_start} <br/>
					<b>Shift End:</b> {shift_end}
					<br/><br/>
					Submit a Shift Permission for the employee to give an excuse and not need to penalize
					<a class="btn btn-primary" href="/app/shift-permission/new-shift-permission-1">Submit Shift Permission</a>&nbsp;
					<br/><br/>
					Issue penalty for the employee
					<a class='btn btn-primary btn-danger no-punch-in' id='{employee}_{date}_{shift}' href="/app/penalty-issuance/new-penalty-issuance-1">Issue Penalty</a>
					""").format(site=recipient.site, shift_type=recipient.shift_type, shift_start=recipient.start_datetime, shift_end=recipient.end_datetime, shift=recipient.shift, date=cstr(now_time), employee=recipient.name, time=checkout_time)
				if action_user is not None:
						send_notification(title, subject, action_message, category, [action_user])

				notify_message = _("""Note that {employee} from Shift {shift} has Not Checked Out yet.""").format(employee=recipient.employee_name, shift=recipient.shift)
				if Role:
						notify_user = get_notification_user(recipient.name,recipient.shift, Role)
						if notify_user is not None:
							send_notification(title, subject, notify_message, category, notify_user)
@frappe.whitelist()
def send_notification(title, subject, message, category, recipients):
	for user in recipients:
		notification = frappe.new_doc("Notification Log")
		notification.title = title
		notification.subject = subject
		notification.email_content = message
		notification.document_type = "Notification Log"
		notification.for_user = user
		notification.document_name = " "
		notification.category = category
		notification.one_fm_mobile_app = 1
		notification.save(ignore_permissions=True)
		notification.document_name = notification.name
		notification.save(ignore_permissions=True)
		frappe.db.commit()

def get_active_shifts(now_time):
	return frappe.db.sql("""
		SELECT
			name, start_time, end_time,
			has_split_shift, first_shift_end_time, second_shift_start_time,
			notification_reminder_after_shift_start, late_entry_grace_period,
			notification_reminder_after_shift_end, allow_check_out_after_shift_end_time,
			supervisor_reminder_shift_start, supervisor_reminder_start_ends, deadline
		FROM `tabShift Type`
		WHERE
			CAST('{current_time}' as date)
			BETWEEN
				CAST(start_time as date)
			AND
				IF(end_time < start_time, DATE_ADD(CAST(end_time as date), INTERVAL 1 DAY), CAST(end_time as date))
	""".format(current_time=now_time), as_dict=1)

def checkin_checkout_query(date, shift_type, log_type):
	if log_type == "IN":
		permission_type = ("Arrive Late", )
	else:
		permission_type = ("Leave Early",)

	query = frappe.db.sql("""SELECT DISTINCT emp.user_id, emp.name , emp.employee_name, emp.holiday_list, tSA.shift, tSA.shift_type, tSA.site, tSA.start_datetime, tSA.end_datetime
					FROM `tabShift Assignment` tSA, `tabEmployee` emp
					WHERE
						tSA.employee=emp.name
					AND tSA.start_date='{date}'
					AND tSA.shift_type='{shift_type}'
					AND tSA.docstatus=1
					AND emp.auto_attendance = 0
					and emp.status = "Active"
					AND tSA.start_date NOT IN
					(SELECT holiday_date from `tabHoliday` h
					WHERE
						h.parent = emp.holiday_list
					AND h.holiday_date = '{date}')
					AND emp.name NOT IN
					(SELECT employee FROM `tabShift Permission` emp_sp
						WHERE
							emp_sp.workflow_state='Approved'
						AND emp_sp.shift_type='{shift_type}'
						AND emp_sp.date='{date}'
						AND emp_sp.permission_type IN {permission_type}
					UNION ALL
					SELECT employee FROM `tabAttendance Request` att_req
						WHERE
							att_req.workflow_state='Approved'
						AND att_req.reason='Work From Home'
						AND CAST('{date} ' as date) BETWEEN att_req.from_date AND att_req.to_date
					UNION ALL
					SELECT employee FROM `tabLeave Application` LA
						WHERE
							LA.workflow_state='Approved'
						AND CAST('{date} ' as date) BETWEEN LA.from_date AND LA.to_date
					UNION ALL
					SELECT employee FROM `tabEmployee Checkin` empChkin
						WHERE
							empChkin.log_type='{log_type}'
						AND empChkin.skip_auto_attendance=0
						AND date(empChkin.time)='{date}'
						AND empChkin.shift_type='{shift_type}')
					""".format(date=cstr(date), shift_type=shift_type, log_type=log_type, permission_type=permission_type), as_dict=1)
	return query



def remove_assignment(docname,doctype=None):
    """Remove all user assignments in a document, 
    It defaults to attendance check if no doctype is set"""
    if not doctype:
        doctype="Attendance Check" 
    open_todo = get_open_todos(doctype,docname)
    if open_todo:
        for each in open_todo:
            cancel_assignment(doctype, docname, each.allocated_to, ignore_permissions=True)

@frappe.whitelist()
def get_action_user(employee, shift):
	"""
			Shift > Site > Project > Reports to
	"""
	action_user = None
	Role = None

	operations_shift = frappe.get_doc("Operations Shift", shift)
	operations_site = frappe.get_doc("Operations Site", operations_shift.site)
	project = frappe.get_doc("Project", operations_site.project)
	report_to = frappe.get_value("Employee", {"name":employee},["reports_to"])
	current_user = frappe.get_value("Employee", {"name":employee},["user_id"])

	if report_to:
		action_user = get_employee_user_id(report_to)
		Role = "Report To"
	else:
		if operations_site.site_supervisor:
			site_supervisor = get_employee_user_id(operations_site.site_supervisor)
			if site_supervisor != operations_shift.owner and site_supervisor != current_user:
				action_user = site_supervisor
				Role = "Site Supervisor"

		elif operations_shift.supervisor:
			shift_supervisor = get_employee_user_id(operations_shift.supervisor)
			if shift_supervisor != operations_shift.owner and shift_supervisor != current_user:
				action_user = shift_supervisor
				Role = "Shift Supervisor"

		elif operations_site.project:
			if project.project_manager:
				project_manager = get_employee_user_id(project.project_manager)
				if project_manager != operations_shift.owner and project_manager != current_user:
					action_user = project_manager
					Role = "Project Manager"

	return action_user, Role

@frappe.whitelist()
def get_notification_user(employee, shift, Role):
	"""
			Shift > Site > Project > Reports to
	"""
	operations_shift = frappe.get_doc("Operations Shift", shift)
	operations_site = frappe.get_doc("Operations Site", operations_shift.site)
	project = frappe.get_doc("Project", operations_site.project)
	project_manager = site_supervisor = shift_supervisor = None

	reports_to = frappe.get_value("Employee", {"name":employee},["reports_to"])

	if operations_site.project and project.project_manager and get_employee_user_id(project.project_manager) != operations_shift.owner:
		project_manager = get_employee_user_id(project.project_manager)
	if operations_site.site_supervisor and get_employee_user_id(operations_site.site_supervisor) != operations_shift.owner:
		site_supervisor = get_employee_user_id(operations_site.site_supervisor)
	elif operations_shift.supervisor and get_employee_user_id(operations_shift.supervisor) != operations_shift.owner:
		shift_supervisor = get_employee_user_id(operations_shift.supervisor)

	if Role == "Report To" and reports_to:
		notify_user = [get_employee_user_id(reports_to)]
	elif Role == "Shift Supervisor" and site_supervisor and project_manager:
		notify_user = [site_supervisor,project_manager]
	elif Role == "Site Supervisor" and project_manager:
		notify_user = [project_manager]
	else:
		notify_user = []

	return notify_user

def checkin_deadline():

	if not frappe.db.get_single_value('HR and Payroll Additional Settings', 'checkin_deadline'):
		return

	now_time = now_datetime().strftime("%Y-%m-%d %H:%M")
	shifts_list = get_active_shifts(now_time)

	frappe.enqueue(mark_deadline_attendance, shifts_list=shifts_list, now_time = now_time, is_async=True, queue='long')

def mark_deadline_attendance(shifts_list, now_time):
	for shift in shifts_list:
		date = getdate()
		if shift.start_time < shift.end_time and nowtime() < cstr(shift.start_time):
			date = getdate() - timedelta(days=1)

		if shift.deadline==1:
			recipients = []
			if shift.has_split_shift == 1 and (now_time == shift.start_time + ((shift.first_shift_end_time - shift.start_time)/2) or now_time == shift.second_shift_start_time + ((shift.end_time -shift.second_shift_start_time)/2)):
				start_time_1 = datetime.strptime(cstr(date)+" "+cstr(shift.start_time - timedelta(minutes=cint(shift.begin_check_in_before_shift_start_time))), '%Y-%m-%d %H:%M:%S')
				start_time_2 = datetime.strptime(cstr(date)+" "+cstr(shift.second_shift_start_time - timedelta(minutes=cint(shift.begin_check_in_before_shift_start_time))), '%Y-%m-%d %H:%M:%S')
				recipients = frappe.db.sql("""
					SELECT DISTINCT emp.name FROM `tabShift Assignment` tSA, `tabEmployee` emp
					WHERE
						tSA.employee = emp.name
					AND tSA.start_date='{date}'
					AND tSA.shift_type='{shift_type}'
					AND tSA.docstatus=1
					AND tSA.employee
					NOT IN(SELECT employee FROM `tabShift Permission` emp_sp
					WHERE
						emp_sp.employee=emp.name
					AND emp_sp.workflow_state="Approved"
					AND emp_sp.shift_type='{shift_type}'
					AND emp_sp.date='{date}'
					AND emp_sp.permission_type="Arrive Late")
					AND tSA.employee
					NOT IN(SELECT employee FROM `tabAttendance Request` att_req
					WHERE
						att_req.employee=emp.name
					AND att_req.workflow_state='Approved'
					AND att_req.reason='Work From Home'
					AND CAST('{date} ' as date) BETWEEN att_req.from_date AND att_req.to_date)
					AND tSA.employee
					NOT IN(SELECT employee FROM `tabLeave Application` LA
					WHERE
						LA.employee=emp.name
					AND LA.workflow_state='Approved'
					AND CAST('{date} ' as date) BETWEEN LA.from_date AND LA.to_date)
					AND tSA.employee
					NOT IN(SELECT employee FROM `tabEmployee Checkin` empChkin
					WHERE
						empChkin.log_type="IN"
					AND empChkin.skip_auto_attendance=0
					AND date(empChkin.time)='{date}'
					AND empChkin.time BETWEEN '{start_time_1}' and '{now_time}'
					OR empChkin.time BETWEEN '{start_time_2}' and '{now_time}'
					AND empChkin.shift_type='{shift_type}')
					AND tSA.start_date
					NOT IN(SELECT holiday_date from `tabHoliday` h
					WHERE
						h.parent = emp.holiday_list
					AND h.holiday_date = '{date}')
				""".format(date=cstr(date), shift_type=shift.name, start_time_1 = start_time_1, start_time_2 = start_time_2, now_time = now_time), as_list=1)

			elif now_time == shift.start_time + ((shift.end_time - shift.start_time)/2):
				recipients = frappe.db.sql("""
					SELECT DISTINCT emp.name FROM `tabShift Assignment` tSA, `tabEmployee` emp
					WHERE
						tSA.employee = emp.name
					AND tSA.start_date='{date}'
					AND tSA.shift_type='{shift_type}'
					AND tSA.docstatus=1
					AND tSA.employee
					NOT IN(SELECT employee FROM `tabShift Permission` emp_sp
					WHERE
						emp_sp.employee=emp.name
					AND emp_sp.workflow_state="Approved"
					AND emp_sp.shift_type='{shift_type}'
					AND emp_sp.date='{date}'
					AND emp_sp.permission_type="Arrive Late")
					AND tSA.employee
					NOT IN(SELECT employee FROM `tabAttendance Request` att_req
					WHERE
						att_req.employee=emp.name
					AND att_req.workflow_state='Approved'
					AND att_req.reason='Work From Home'
					AND CAST('{date} ' as date) BETWEEN att_req.from_date AND att_req.to_date)
					AND tSA.employee
					NOT IN(SELECT employee FROM `tabLeave Application` LA
					WHERE
						LA.employee=emp.name
					AND LA.workflow_state='Approved'
					AND CAST('{date} ' as date) BETWEEN LA.from_date AND LA.to_date)
					AND tSA.employee
					NOT IN(SELECT employee FROM `tabEmployee Checkin` empChkin
					WHERE
						empChkin.log_type="IN"
					AND empChkin.skip_auto_attendance=0
					AND date(empChkin.time)='{date}'
					AND empChkin.shift_type='{shift_type}')
					AND tSA.start_date
					NOT IN(SELECT holiday_date from `tabHoliday` h
					WHERE
						h.parent = emp.holiday_list
					AND h.holiday_date = '{date}')
				""".format(date=cstr(date), shift_type=shift.name), as_list=1)

			if len(recipients) > 0:
				employees = [recipient[0] for recipient in recipients if recipient[0]]

				for employee in employees:
					mark_attendance(employee=employee, attendance_date=date, status='Absent', shift=shift.name)

			frappe.db.commit()

def automatic_checkout():
	now_time = now_datetime().strftime("%Y-%m-%d %H:%M")
	shifts_list = get_active_shifts(now_time)
	for shift in shifts_list:
		# shift_end is equal to now time - notification reminder in mins
		if strfdelta(shift.end_time, '%H:%M:%S') == cstr((get_datetime(now_time) - timedelta(minutes=cint(shift.allow_check_out_after_shift_end_time))).time()):
			date = getdate() if shift.start_time < shift.end_time else (getdate() - timedelta(days=1))
			recipients = frappe.db.sql("""
				SELECT DISTINCT emp.name FROM `tabShift Assignment` tSA, `tabEmployee` emp
				WHERE
					tSA.employee = emp.name
				AND tSA.start_date='{date}'
				AND tSA.shift_type='{shift_type}'
				AND tSA.docstatus=1
				AND tSA.employee
				NOT IN(SELECT employee FROM `tabEmployee Checkin` empChkin
				WHERE
					empChkin.log_type="OUT"
				AND empChkin.skip_auto_attendance=0
				AND date(empChkin.time)='{date}'
				AND empChkin.shift_type='{shift_type}')
			""".format(date=cstr(date), shift_type=shift.name), as_list=1)
			if len(recipients) > 0:
				recipients = [recipient[0] for recipient in recipients if recipient[0]]
				for recipient in recipients:
					checkin = frappe.new_doc("Employee Checkin")
					checkin.employee = recipient
					checkin.log_type = "OUT"
					checkin.skip_auto_attendance = 0
					checkin.save()

			frappe.db.commit()

@frappe.whitelist()
def issue_penalty(employee, date, penalty_code, shift, issuing_user, penalty_location):
	from one_fm.legal.doctype.penalty_issuance.penalty_issuance import submit_through_process

	issuing_employee = frappe.get_value("Employee", {"user_id": issuing_user})
	penalty = frappe.get_value("Penalty Type", {"penalty_code" : penalty_code})
	site, project = frappe.get_value("Operations Shift", shift, ["site", "project"])
	site_location = frappe.get_value("Operations Site", site, "site_location")

	employee_id, employee_name, designation = frappe.get_value("Employee", employee, ["name", "employee_name", "designation"])

	penalty_issuance = frappe.new_doc("Penalty Issuance")
	penalty_issuance.penalty_category = "Performance"
	penalty_issuance.issuing_time = now_datetime()
	penalty_issuance.location = penalty_location
	penalty_issuance.penalty_location = "Head Office"
	penalty_issuance.penalty_occurence_time = date
	penalty_issuance.shift = shift
	penalty_issuance.site = site
	penalty_issuance.project = project
	penalty_issuance.site_location = site_location
	penalty_issuance.append("employees", {
		"employee_id": employee_id,
		"employee_name": employee_name,
		"designation": designation,
	})
	penalty_issuance.append("penalty_issuance_details",{
		"penalty_type": penalty,
		"exact_notes": penalty
	})
	penalty_issuance.issuing_employee = issuing_employee
	penalty_issuance.flags.ignore_permissions = True
	penalty_issuance.insert()
	submit_through_process(penalty_issuance)
	frappe.msgprint(_('A penalty has been issued against {0}'.format(employee_name)))

def fetch_non_shift(date, s_type):
	if s_type == "AM":
		roster = frappe.db.sql("""SELECT @roster_type := 'Basic' as roster_type, @start_datetime := "{date} 08:00:00" as start_datetime, @end_datetime := "{date} 17:00:00" as end_datetime,
				name as employee, employee_name, department, holiday_list, default_shift as shift_type, checkin_location, shift, site from `tabEmployee` E
				WHERE E.shift_working = 0
				AND E.status='Active'
				AND E.attendance_by_timesheet != 1
				AND E.default_shift IN(
					SELECT name from `tabShift Type` st
					WHERE st.start_time >= '01:00:00'
					AND  st.start_time < '13:00:00')
				AND NOT EXISTS(SELECT * from `tabHoliday` h
					WHERE
						h.parent = E.holiday_list
					AND h.holiday_date = '{date}')
		""".format(date=cstr(date)), as_dict=1)
	else:
		roster = frappe.db.sql("""SELECT @roster_type := 'Basic' as roster_type, name as employee, employee_name, department, holiday_list, default_shift as shift_type, checkin_location, shift, site from `tabEmployee` E
				WHERE E.shift_working = 0
				AND E.status='Active'
				AND E.attendance_by_timesheet != 1
				AND E.default_shift IN(
					SELECT name from `tabShift Type` st
					WHERE st.start_time < '01:00:00' OR st.start_time >= '13:00:00'
					)
				AND NOT EXISTS(SELECT * from `tabHoliday` h
					WHERE
						h.parent = E.holiday_list
					AND h.holiday_date = '{date}')
		""".format(date=cstr(date)), as_dict=1)
	return roster


def create_client_event_shift_assignment(date):
	date = cstr(getdate())
	employment_type = ["Full-time", "Part-time", "Intern", "Subcontractor"]
	roster = get_client_event_schedule(date, employment_type)
	if not roster:
		return
	for employee_schedule in roster:
		existing_assignments = frappe.db.get_list(
			"Shift Assignment",
			filters={
				'employee': employee_schedule.employee,
				'start_date': employee_schedule.start_datetime.date(),
				'docstatus': 1,
				'is_event_based_shift': 1
			},
			fields=['name']
		)
		if existing_assignments:
			continue
		try:
			shift_assignment = frappe.get_doc(
				{
					"doctype": "Shift Assignment",
					"employee": employee_schedule.employee,
					"employee_name": employee_schedule.employee_name,
					"start_date": employee_schedule.start_datetime.date(),
					"end_date": employee_schedule.end_datetime.date(),
					"shift": employee_schedule.shift,
					"employee_schedule": employee_schedule.name,
					"site": employee_schedule.site,
					"project": employee_schedule.project,
					"is_event_based_shift": 1,
					"event_staff": employee_schedule.event_staff,
					"start_datetime": employee_schedule.start_datetime,
					"end_datetime": employee_schedule.end_datetime,
					"site_location": employee_schedule.site_location,
				}
			)
			shift_assignment.insert(ignore_permissions=True)
			shift_assignment.submit()
		except Exception as e:
			frappe.log_error(message=frappe.get_traceback(), title='Error Creating Client Event Shift Assignment')

def get_client_event_schedule(date, employment_type):
	from frappe.query_builder import DocType

	EmployeeSchedule = DocType('Employee Schedule')
	Employee = DocType('Employee')

	return (
		frappe.qb.from_(EmployeeSchedule)
		.select(EmployeeSchedule.star)
		.where(
			(EmployeeSchedule.date == date) &
			(EmployeeSchedule.roster_type == "Basic") &
			(EmployeeSchedule.is_event_schedule == 1) &
			(EmployeeSchedule.employee.isin(
				frappe.qb.from_(Employee)
				.select(Employee.name)
				.where(
					(Employee.status == "Active") &
					(Employee.employment_type.isin(employment_type))
				)
			))
		)
	).run(as_dict=True)

def end_previous_shifts(time):
	shift_type = get_shift_type(time)
	query = f"""
		UPDATE `tabShift Assignment`
		SET end_date=DATE(end_datetime)
		WHERE
		end_date IS NULL AND shift_type IN {tuple(shift_type)} AND docstatus=1 AND roster_type in ('Basic', 'Over-Time')
	;"""
	shift_assignments = frappe.db.sql(query, values=[], as_dict=1)
	frappe.db.commit()

def get_shift_type(time):
	if time == "AM":
		shift_type = frappe.get_list("Shift Type", {"start_time": [">=", "01:00"], "start_time": ["<", "13:00"]},['name'], pluck='name')
	else:
		shift_type = frappe.get_list("Shift Type", {"start_time": [">=", "13:00"]},['name'], pluck='name')
	return shift_type

def resolve_shift_type(shift_type_name, shift_types_dict, default_shift, date):
	"""Resolve a shift type with computed start_datetime/end_datetime.
	First checks the pre-filtered dict, then looks up from DB (and caches), then falls back to default.
	"""
	matched_shift = shift_types_dict.get(shift_type_name)
	if not matched_shift:
		fetched_shift = frappe.db.get_value("Shift Type", shift_type_name, ["name", "shift_type", "start_time", "end_time"], as_dict=True)
		if fetched_shift:
			fetched_shift.start_datetime = f"{date} {(datetime.min + fetched_shift.start_time).time()}"
			if fetched_shift.end_time.total_seconds() < fetched_shift.start_time.total_seconds():
				fetched_shift.end_datetime = f"{add_days(date, 1)} {(datetime.min + fetched_shift.end_time).time()}"
			else:
				fetched_shift.end_datetime = f"{date} {(datetime.min + fetched_shift.end_time).time()}"
			matched_shift = fetched_shift
		else:
			matched_shift = default_shift
		# Cache so the same shift type is not looked up again
		shift_types_dict[shift_type_name] = matched_shift
	return matched_shift

def create_shift_assignment(roster, date, time):
	try:
		owner = frappe.session.user
		creation = now()
		shift_type = get_shift_type(time)
		shift_types = frappe.db.get_list("Shift Type", filters={'name':['IN', shift_type]},
			fields=['name', 'shift_type', 'start_time', 'end_time'])
		shift_types_dict = {}
		for i in shift_types:
			i.start_datetime = f"{date} {(datetime.min + i.start_time).time()}"
			if i.end_time.total_seconds() < i.start_time.total_seconds():
				i.end_datetime = f"{add_days(date, 1)} {(datetime.min + i.end_time).time()}"
			else:
				i.end_datetime = f"{date} {(datetime.min + i.end_time).time()}"
			shift_types_dict[i.name] = i
		default_shift = frappe.get_doc("Shift Type", '"Standard|Morning|08:00:00-17:00:00|9 hours"').as_dict()


		existing_shift = frappe.db.get_list("Shift Assignment", filters={
			'start_date': date,
			'shift_type': ['IN', shift_type],
			'docstatus': 1,
			'roster_type': ['IN', ['Basic']],
			'status':'Active',
			},
			fields=['employee']
		)

		existing_shift_list = [i.employee for i in existing_shift]
		shift_request = frappe.db.get_list("Shift Request", filters={
			'employee': ['IN', [i.employee for i in roster]],
			'from_date': ['<=', date],
			'to_date': ['>=', date],
			'roster_type': "Basic",
			'workflow_state': 'Approved'
			},
			fields=['*']
		)
		shift_request_dict = {}
		for i in shift_request:
			shift_request_dict[i.employee] = i

		sites = []
		for i in roster:
			if not i.site in sites:
				sites.append(i.site)
		sites_list = frappe.db.get_list("Operations Site", filters={'name': ['IN', sites]}, fields=['name', 'site_location'])
		sites_list_dict = {}
		for i in sites_list:
			sites_list_dict[i.name] = i.site_location

		# remove employees with approved leaves
		todays_leaves = get_today_leaves(str(date))
		employees_on_vacation = [i.name for i in frappe.db.get_list("Employee", {'status':'Vacation'})]
		for i in employees_on_vacation:
			if not i in todays_leaves:
				todays_leaves.append(i)
		roster = [i for i in roster if not i.employee in todays_leaves]
		if roster:
			query_head = """
				INSERT INTO `tabShift Assignment` (`name`, `company`, `docstatus`, `employee`, `employee_name`, `shift_type`, `site`, `project`, `status`,
				`shift_classification`, `site_location`, `start_date`, `start_datetime`, `end_datetime`, `department`,
				`shift`, `operations_role`, `post_abbrv`, `roster_type`, `owner`, `modified_by`, `creation`, `modified`,
				`shift_request`, `check_in_site`, `check_out_site`,`custom_day_off_ot`, `employee_schedule`, `custom_on_the_job_training`,
				`custom_is_day_off_reliever`, `custom_is_weekend_reliever`, `custom_is_annual_leave_reliever`, `custom_leave_application`)
				VALUES
			"""
			query_body = """"""
			# check if all roster has been done
			has_rostered = []
			for r in roster:
				_day_off_ot = 0
				_relief_values = f"{cint(r.get('is_day_off_reliever'))}, {cint(r.get('is_weekend_reliever'))}, {cint(r.get('is_annual_leave_reliever'))}, {frappe.db.escape(r.get('leave_application') or '')}"
				if not r.employee in existing_shift_list:
					if shift_request_dict.get(r.employee):
						_shift_request = shift_request_dict.get(r.employee)
						_shift_type = resolve_shift_type(_shift_request.shift_type, shift_types_dict, default_shift, date)
						_project_r = frappe.db.get_value("Operations Shift", {'name':_shift_request.operations_shift}, ['project'])
						shift_r_start_time = date+ " " + str(_shift_type.start_time)
						_day_off_ot = 1 if  shift_request_dict.get(r.employee).get('purpose') == 'Day Off Overtime' else 0

						if _shift_type.start_time > _shift_type.end_time:
							shift_r_end_time = str(add_to_date(date, days=1))+ " " + str(_shift_type.end_time)
						else:
							shift_r_end_time = str(date)+ " " + str(_shift_type.end_time)

						query_body += f"""
						(
							"HR-SHA-{date}-{r.employee}", "{frappe.defaults.get_user_default('company')}", 1, "{r.employee}", "{r.employee_name}", '{_shift_request.shift_type}',
							"{_shift_request.site or ''}", "{_project_r or ''}", 'Active', '{_shift_request.shift_type}', "{sites_list_dict.get(_shift_request.site) or ''}", "{date}",
							"{shift_r_start_time or str(date)+' 08:00:00'}", "{shift_r_end_time or str(date)+' 17:00:00'}", "{r.department}",
							"{_shift_request.operations_shift or ''}", "{_shift_request.operations_role or ''}", "{r.post_abbrv or ''}", "{_shift_request.roster_type}",
							"{owner}", "{owner}", "{creation}", "{creation}", "{_shift_request.name}", "{_shift_request.check_in_site}", "{_shift_request.check_out_site}","{_day_off_ot}", "{r.name}", "{r.on_the_job_training if r.employee_availability == 'On-the-job Training' else ''}", {_relief_values}),"""
					else:
						_shift_type = resolve_shift_type(r.shift_type, shift_types_dict, default_shift, date)
						query_body += f"""
						(
							"HR-SHA-{date}-{r.employee}", "{frappe.defaults.get_user_default('company')}", 1, "{r.employee}", "{r.employee_name}", '{r.shift_type}',
							"{r.site or ''}", "{r.project or ''}", 'Active', '{_shift_type.shift_type}', "{sites_list_dict.get(r.site) or ''}", "{date}",
							"{_shift_type.start_datetime or str(date)+' 08:00:00'}",
							"{_shift_type.end_datetime or str(date)+' 17:00:00'}", "{r.department}", "{r.shift or ''}", "{r.operations_role or ''}", "{r.post_abbrv or ''}", "{r.roster_type}",
							"{owner}", "{owner}", "{creation}", "{creation}", '', '', '',"{_day_off_ot}", '{r.name}', "{r.on_the_job_training if r.employee_availability == 'On-the-job Training' else ''}", {_relief_values}),"""
				else:
					has_rostered.append(r.employee_name)

			if query_body:
				query_body = query_body[:-1]
				query = query_head + query_body + f"""
					ON DUPLICATE KEY UPDATE
					modified_by = VALUES(modified_by),
					docstatus = VALUES(docstatus),
					modified = "{creation}",
					operations_role = VALUES(operations_role),
					post_abbrv = VALUES(post_abbrv),
					roster_type = VALUES(roster_type),
					shift = VALUES(shift),
					project = VALUES(project),
					site = VALUES(site),
					shift_type = VALUES(shift_type),
					employee = VALUES(employee),
					employee_name = VALUES(employee_name),
					site_location = VALUES(site_location),
					start_datetime = VALUES(start_datetime),
					end_datetime = VALUES(end_datetime),
					department = VALUES(department),
					shift_request = VALUES(shift_request),
					check_in_site = VALUES(check_in_site),
					check_out_site = VALUES(check_out_site),
					shift_classification = VALUES(shift_classification),
					status = VALUES(status),
					custom_day_off_ot = '{_day_off_ot}',
					employee_schedule = VALUES(employee_schedule),
					custom_on_the_job_training = VALUES(custom_on_the_job_training),
					custom_is_day_off_reliever = VALUES(custom_is_day_off_reliever),
					custom_is_weekend_reliever = VALUES(custom_is_weekend_reliever),
					custom_is_annual_leave_reliever = VALUES(custom_is_annual_leave_reliever),
					custom_leave_application = VALUES(custom_leave_application)
				"""
				frappe.db.sql(query, values=[], as_dict=1)
				frappe.db.commit()

	except Exception as e:
		frappe.log_error(title=f'Shift Assignment - {time}', message=frappe.get_traceback())
		sender = frappe.get_value("Email Account", filters = {"default_outgoing": 1}, fieldname = "email_id") or None
		recipient = frappe.get_value("Email Account", {"name":"Support"}, ["email_id"])
		msg = frappe.render_template('one_fm/templates/emails/missing_shift_assignment.html', context={"rosters": roster})
		sendemail(sender=sender, recipients= recipient, content=msg, subject="Shift Assignment Failed")

def validate_shift_assignment(is_scheduled_event=True):
	"""
    Args:
        is_scheduled_event -> Boolean (Default True) If method is triggered from anywhere else than the scheduled event, Pass "False" to avoid email trigger check from "ONEFM General Setting"
    """
	date = cstr(getdate())
	now = datetime.strptime(format(datetime.now() + timedelta(hours=1), "%d-%m-%Y %H:00:00"), "%d-%m-%Y %H:00:00")
	now_time = now.time()
	shift_request = frappe.db.sql("""
			SELECT * from `tabShift Request` SR
				WHERE '{date}' BETWEEN SR.from_date AND SR.to_date
				AND SR.workflow_state = 'Approved'
				AND SR.employee
					NOT IN (Select employee from `tabShift Assignment` tSA
					WHERE tSA.employee = SR.employee
					AND tSA.start_date='{date}')
				AND SR.shift_type IN(
					SELECT name from `tabShift Type` st
					WHERE st.start_time = '{now_time}')
				AND SR.employee
					IN (Select employee from `tabEmployee` E
					WHERE E.name = SR.employee
					AND E.status = 'Active')""".format(now_time=now_time,date=cstr(date), now=now), as_dict=1)

	# WI-002437: a double shift waiting on the DSOT Approver has no Shift Assignment on
	# purpose, and a rejected one never will have. Reporting either as a missed assignment
	# sends Support looking for a problem this system created deliberately.
	roster = frappe.db.sql("""
			SELECT * from `tabEmployee Schedule` ES
				WHERE ES.start_datetime = '{now}'
				AND ES.employee_availability = "Working"
				AND {unworked}
				AND ES.is_replaced = 0
				AND ES.employee
					NOT IN (Select employee from `tabShift Assignment` tSA
					WHERE tSA.employee = ES.employee
					AND tSA.start_date='{date}')
				AND ES.employee
					IN (Select employee from `tabEmployee` E
					WHERE E.name = ES.employee
					AND E.status = 'Active')""".format(date=cstr(date), now=now, unworked=worked_shift_sql("ES")), as_dict=1)

	non_shift = frappe.db.sql("""SELECT @roster_type := 'Basic' as roster_type, name as employee, employee_name, department, holiday_list, default_shift as shift_type, checkin_location, shift, site from `tabEmployee` E
				WHERE E.shift_working = 0
				AND E.status='Active'
				AND E.attendance_by_timesheet != 1
				AND E.default_shift IN(
					SELECT name from `tabShift Type` st
					WHERE st.start_time = '{now_time}')
				AND E.employee
					NOT IN (Select employee from `tabShift Assignment` tSA
					WHERE tSA.employee = E.employee
					AND tSA.start_date='{date}')
				AND NOT EXISTS(SELECT * from `tabHoliday` h
					WHERE
						h.parent = E.holiday_list
					AND h.holiday_date = '{date}')""".format(now_time=now_time, date=cstr(date)), as_dict=1)

	if non_shift:
		roster.extend(non_shift)

	if shift_request:
		roster_emp = shift_request
		employee_list = [i.employee for i in shift_request]
		for r in roster:
			if r.employee not in employee_list:
				roster_emp.append(r)

	if len(roster)>0:
		missing_shift_assignment_support_email(roster, is_scheduled_event)

def missing_shift_assignment_support_email(roster, is_scheduler_email=False):
	sender = frappe.get_value("Email Account", filters = {"default_outgoing": 1}, fieldname = "email_id") or None
	recipient = frappe.get_value("Email Account", {"name":"Support"}, ["email_id"])
	if not recipient:
		return
	msg = frappe.render_template('one_fm/templates/emails/missing_shift_assignment.html', context={"rosters": roster})
	sendemail(sender=sender, recipients= recipient, content=msg, subject="Missed Shift Assignments List", is_scheduler_email=is_scheduler_email)

def create_overtime_shift_assignment(schedule, date):
		try:
			# Idempotency guard: the scheduler runs every 5 minutes, so skip if an
			# Over-Time Shift Assignment already exists for this employee on this date.
			# This also covers assignments created via the roster "Schedule Overtime"
			# action, so the cron never produces a duplicate.
			if frappe.db.exists("Shift Assignment", {
				"employee": schedule.employee,
				"roster_type": schedule.roster_type,
				"start_date": date,
				"docstatus": 1,
			}):
				return
			shift_assignment = frappe.new_doc("Shift Assignment")
			shift_assignment.start_date = date
			shift_assignment.employee = schedule.employee
			shift_assignment.employee_name = schedule.employee_name
			shift_assignment.department = schedule.department
			shift_assignment.operations_role = schedule.operations_role
			shift_assignment.shift = schedule.shift if schedule.get('doctype') !="Shift Request" else schedule.get('operations_shift')
			shift_assignment.site = schedule.site
			shift_assignment.project = schedule.project
			shift_assignment.shift_type = schedule.shift_type
			shift_assignment.operations_role = schedule.operations_role
			shift_assignment.post_abbrv = schedule.post_abbrv
			shift_assignment.roster_type = schedule.roster_type
			shift_assignment.site_location = schedule.checkin_location
			set_relief_fields(shift_assignment, schedule)
			if schedule.doctype == 'Shift Request':
				shift_assignment.shift_request = schedule.name
				if schedule.check_in_site and schedule.check_out_site:
					shift_assignment.check_in_site = shift_assignment.check_in_site
					shift_assignment.check_out_site = shift_assignment.check_out_site
			shift_assignment.submit()
		except frappe.ValidationError:
			pass
		except Exception:
			# Log all the errors except the OverlappingShiftError(ValidationError)
			frappe.log_error(title="Create Overtime Shift Assignment", message=frappe.get_traceback())

def set_relief_fields(shift_assignment, schedule):
	"""Copy the Employee Schedule relief flags and covered leave onto the Shift Assignment."""
	shift_assignment.custom_is_day_off_reliever = cint(schedule.get("is_day_off_reliever"))
	shift_assignment.custom_is_weekend_reliever = cint(schedule.get("is_weekend_reliever"))
	shift_assignment.custom_is_annual_leave_reliever = cint(schedule.get("is_annual_leave_reliever"))
	shift_assignment.custom_leave_application = schedule.get("leave_application")

def _handle_existing_shifts_for_rambo(schedule, date):
	"""
	Pre-process existing shifts before creating a Rambo Shift Assignment.

	Background:
	  When a Rambo Assignment is submitted, it updates the Employee Schedule
	  IN-PLACE (because of the naming constraint: employee + date + roster_type).
	  This means the Employee Schedule name stays the same but the shift details
	  change.  Any previously-created Shift Assignment is now stale — it was
	  built for the OLD shift, not the new Rambo shift.

	This function handles two scenarios:

	Scenario 1 — Cancel stale Shift Assignment (unstarted old shift):
	  If an existing Shift Assignment is linked to this Employee Schedule but
	  was created for a DIFFERENT shift_type (i.e. the old shift before Rambo
	  updated the schedule), AND it has NO checkin logs, cancel it so a new SA
	  can be created with the correct Rambo shift details.

	Scenario 2 — Reclassify Rambo as overtime:
	  If the employee already has a completed shift with attendance for the
	  day, update the Rambo Employee Schedule's roster_type to "Over-Time".

	Args:
		schedule: frappe._dict of the Rambo Employee Schedule row.
		date: str, the current date (YYYY-MM-DD).

	Returns:
		bool: True if the schedule should be skipped (do NOT create a
		      Shift Assignment), False to proceed normally.
	"""
	employee = schedule.employee

	# ── Scenario 1: Cancel stale Shift Assignment ──────────────────────
	# Check if an existing submitted SA is linked to this Employee Schedule
	existing_sa = frappe.db.get_value(
		"Shift Assignment",
		{"employee_schedule": schedule.name, "docstatus": 1},
		["name", "shift_type"],
		as_dict=True
	)

	if existing_sa:
		# Compare the SA's shift_type with the schedule's current shift_type.
		# If they differ, Rambo updated the schedule but the old SA is stale.
		if existing_sa.shift_type != schedule.shift_type:
			# Verify the old SA has NO checkin logs before cancelling
			has_checkin_logs = frappe.db.exists(
				"Employee Checkin",
				{"shift_assignment": existing_sa.name}
			)

			if not has_checkin_logs:
				# Also verify the old shift starts AFTER the Rambo shift ends
				# (same-day comparison using Shift Type times)
				rambo_end_time = None
				old_start_time = None

				if schedule.shift_type:
					rambo_end_time = frappe.db.get_value(
						"Shift Type", schedule.shift_type, "end_time"
					)
				if existing_sa.shift_type:
					old_start_time = frappe.db.get_value(
						"Shift Type", existing_sa.shift_type, "start_time"
					)

				should_cancel = False
				if rambo_end_time and old_start_time:
					# Cancel if old shift starts after Rambo shift ends
					if old_start_time > rambo_end_time:
						should_cancel = True
				else:
					# If we can't compare times (missing shift type),
					# still cancel the stale SA since shift_type changed
					should_cancel = True

				if should_cancel:
					try:
						sa_doc = frappe.get_doc("Shift Assignment", existing_sa.name)
						sa_doc.flags.ignore_permissions = True

						sa_doc.cancel()
						frappe.logger("rambo").info(
							"Cancelled stale Shift Assignment {0} for employee "
							"{1} (shift_type mismatch: SA has '{2}', schedule "
							"now has '{3}')".format(
								existing_sa.name, employee,
								existing_sa.shift_type, schedule.shift_type
							)
						)
						# Return False to allow the new SA to be created
						return False
					except Exception:
						frappe.log_error(
							title="Rambo Shift — Cancel Stale SA",
							message=frappe.get_traceback()
						)
						# If we can't cancel, skip to avoid creating a duplicate
						return True
			else:
				# Old SA has checkin logs — the employee started the old shift.
				# Do NOT cancel it. Skip creating a new SA for this schedule.
				frappe.logger("rambo").info(
					"Shift Assignment {0} for employee {1} has checkin logs. "
					"Skipping Rambo SA creation.".format(
						existing_sa.name, employee
					)
				)
				return True
		else:
			# SA shift_type matches the schedule — SA is already correct.
			# This schedule was already processed. Skip.
			return True

	# ── Scenario 2: Create Over-Time schedule if employee already worked ──
	# Only applies when the Rambo schedule is currently "Basic".
	if schedule.roster_type == "Basic":
		# Check if the employee has ANY submitted Attendance for today
		has_attendance = frappe.db.exists(
			"Attendance",
			{
				"employee": employee,
				"attendance_date": date,
				"docstatus": 1,
				"status": ["!=", "On Leave"],
			}
		)

		if has_attendance:
			# Check that the attended shift also has checkin logs
			# (confirming the employee actually worked)
			attended_sa = frappe.db.get_value(
				"Shift Assignment",
				{
					"employee": employee,
					"start_date": date,
					"docstatus": 1,
				},
				"name"
			)

			has_work_checkins = False
			if attended_sa:
				has_work_checkins = frappe.db.exists(
					"Employee Checkin",
					{"shift_assignment": attended_sa}
				)

			if has_work_checkins:
				# Check if an Over-Time schedule already exists
				ot_schedule_name = frappe.db.get_value(
					"Employee Schedule",
					{
						"employee": employee,
						"date": date,
						"roster_type": "Over-Time",
					},
					"name"
				)

				if not ot_schedule_name:
					# Create a NEW Employee Schedule with roster_type Over-Time
					ot_schedule = frappe.get_doc({
						"doctype": "Employee Schedule",
						"employee": schedule.employee,
						"date": date,
						"employee_availability": schedule.employee_availability,
						"shift": schedule.shift,
						"shift_type": schedule.shift_type,
						"operations_role": schedule.operations_role,
						"site": schedule.site,
						"project": schedule.project,
						"roster_type": "Over-Time",
						"start_datetime": schedule.start_datetime,
						"end_datetime": schedule.end_datetime,
						"is_rambo_schedule": 1,
						"rambo_assignment": schedule.rambo_assignment,
					})
					try:
						ot_schedule.insert()
					except frappe.DuplicateEntryError:
						pass
					ot_schedule_name = frappe.db.get_value(
						"Employee Schedule",
						{"employee": employee, "date": date, "roster_type": "Over-Time"},
						"name"
					) or ot_schedule.name

					frappe.logger("rambo").info(
						"Created Over-Time Employee Schedule {0} for "
						"employee {1} (completed shift with attendance "
						"exists on {2})".format(
							ot_schedule_name, employee, date
						)
					)

				# Reset the original Basic schedule so it is not
				# picked up again by the background job
				frappe.db.set_value(
					"Employee Schedule",
					schedule.name,
					"is_rambo_schedule", 0
				)

				# Update the in-memory schedule dict so the Shift
				# Assignment is created with the new Over-Time schedule
				schedule["name"] = ot_schedule_name
				schedule["roster_type"] = "Over-Time"

	return False


def process_rambo_shift_assignment(schedules, date):
	"""
	Called by the Rambo Shift Assignment map with today's Rambo schedules.
	For each Rambo Employee Schedule row:
	  1. Skip if employee status is "Vacation" or "Not Returned from Leave"
	  2. Skip if employee has Attendance marked "On Leave" for today
	  3. Handle existing shifts: cancel stale SA or reclassify as overtime
	  4. Skip if a correct Shift Assignment already exists
	  5. Otherwise, create and submit a new Shift Assignment
	"""
	# Build skip sets once for all schedules
	todays_leaves = get_today_leaves(date)
	employees_on_vacation = [
		i.name for i in frappe.db.get_list(
			"Employee",
			filters={"status": ["in", ["Vacation", "Not Returned from Leave"]]},
			fields=["name"],
			ignore_permissions=True
		)
	]
	employees_on_leave_attendance = [
		i.employee for i in frappe.db.get_list(
			"Attendance",
			filters={
				"attendance_date": date,
				"status": "On Leave",
				"docstatus": 1
			},
			fields=["employee"],
			ignore_permissions=True
		)
	]

	# Merge all skip employees into one set for fast lookup
	skip_employees = set(todays_leaves + employees_on_vacation + employees_on_leave_attendance)

	for schedule in schedules:
		try:
			# Guard: skip employees on leave / vacation
			if schedule.employee in skip_employees:
				continue

			# Handle existing shifts: cancel stale SA or reclassify as overtime.
			# This MUST run before the "already exists" guard because it may
			# cancel the stale SA, allowing a new one to be created.
			should_skip = _handle_existing_shifts_for_rambo(schedule, date)
			if should_skip:
				continue

			# Guard: skip if a correct Shift Assignment already exists
			if frappe.db.exists("Shift Assignment", {
				"employee_schedule": schedule.name,
				"docstatus": 1
			}):
				continue

			# Create the Shift Assignment
			shift_assignment = frappe.new_doc("Shift Assignment")
			shift_assignment.employee = schedule.employee
			shift_assignment.employee_name = schedule.employee_name
			shift_assignment.department = schedule.department
			shift_assignment.shift_type = schedule.shift_type
			shift_assignment.shift = schedule.shift
			shift_assignment.site = schedule.site
			shift_assignment.project = schedule.project
			shift_assignment.operations_role = schedule.operations_role
			shift_assignment.post_abbrv = schedule.post_abbrv
			shift_assignment.roster_type = schedule.roster_type
			shift_assignment.employee_schedule = schedule.name
			shift_assignment.start_date = get_datetime(schedule.start_datetime).date()
			shift_assignment.start_datetime = schedule.start_datetime
			shift_assignment.end_datetime = schedule.end_datetime
			shift_assignment.custom_day_off_ot = schedule.day_off_ot
			set_relief_fields(shift_assignment, schedule)

			shift_assignment.insert(ignore_permissions=True)
			shift_assignment.submit()

		except frappe.ValidationError:
			# Silently skip overlap / validation errors (e.g. duplicate shift)
			pass
		except Exception:
			frappe.log_error(
				title="Create Rambo Shift Assignment",
				message=frappe.get_traceback()
			)
			continue

	frappe.db.commit()


@frappe.whitelist()
def process_attendance():
	now_time = now_datetime().strftime("%y-%m-%d %H:%M:00")
	shift_types = frappe.get_all("Shift Type", {"last_sync_of_checkin": now_time})
	for shift_type in shift_types:
		frappe.enqueue(mark_auto_attendance, shift_type, worker='long')

def mark_auto_attendance(shift_type):
	doc = frappe.get_doc("Shift Type", shift_type.name)
	doc.process_auto_attendance()


def generate_payroll():
	from one_fm.api.doc_methods.payroll_entry import auto_create_payroll_entry
	'''
		Method to generate payroll on 24th of each month(method calling form cron job for 24th in hooks.py)
	'''
	try:
		auto_create_payroll_entry()
	except Exception:
		frappe.log_error(title="Error Generating Payroll", message=frappe.get_traceback())

#this function is to generate Site Allowance as Earing Component in Salary Slip. It is monthly calculated based on employees attendance
def generate_site_allowance():
	#get list of all site that includes Site Allowance.
	operations_site = frappe.get_all("Operations Site", {"include_site_allowance":"1"},["name","allowance_amount", "project"])

	component_name = frappe.db.get_single_value('HR and Payroll Additional Settings', 'site_allowance_additional_salary_component')
	if not component_name:
		component_name = "Site Allowance"


	#Gather the required Date details such as start date, and respective end date. Get current year and month to get the no. of days in the current month.
	start_date = add_to_date(getdate(), months=-1)
	end_date = get_end_date(start_date, 'monthly')['end_date']
	currentMonth = datetime.now().month
	currentYear = datetime.now().year
	no_of_days = monthrange(currentYear, currentMonth)[1]

	#generate site allowance for each site. Gets the employee and his/her respective no. of days in a given site.
	if operations_site:
			for site in operations_site:
				employee_det = frappe.db.sql("""
							SELECT employee, employee_name, count(attendance_date) as count FROM `tabAttendance`
							WHERE
								site = '{site}'
							AND attendance_date between '{start_date}' and '{end_date}'
							And status = "Present"
							GROUP BY employee
						""".format(site=site.name,start_date = cstr(start_date), end_date = cstr(end_date)), as_dict=1)

				if employee_det:
					for employee in employee_det:
						#calculate Monthly_site_allowance with the rate of allowance per day.
						Monthly_site_allowance =  round(int(site.allowance_amount)/no_of_days, 3)*int(employee["count"])
						notes = f"Project: {site.project} \nSite: {site.name} \nNumber of days worked: {employee['count']} \n\n"
						create_additional_salary(employee["employee"], Monthly_site_allowance, component_name, end_date, notes)

#this function creates additional salary for a given component.
def create_additional_salary(employee, amount, component, end_date, notes):
	try:
		check_add_sal_exists = frappe.db.exists("Additional Salary",
			{"employee": employee, "payroll_date": end_date, "salary_component": component, "docstatus": 1}
		)
		if check_add_sal_exists:
			additional_salary = frappe.get_doc("Additional Salary", check_add_sal_exists)
			additional_salary.amount += amount
			if additional_salary.notes:
				additional_salary.notes += notes
			else:
				additional_salary.notes = notes
			additional_salary.flags.ignore_validate_update_after_submit = True
			additional_salary.save(ignore_permissions=1)
		else:
			additional_salary = frappe.new_doc("Additional Salary")
			additional_salary.employee = employee
			additional_salary.salary_component = component
			additional_salary.amount = amount
			additional_salary.payroll_date = end_date
			additional_salary.company = erpnext.get_default_company()
			additional_salary.overwrite_salary_structure_amount = 1
			additional_salary.notes = notes
			additional_salary.insert()
			additional_salary.submit()
		frappe.db.commit()
	except Exception as e:
		frappe.log_error(title='Additional Salary - {0}'.format(component), message=frappe.get_traceback())

def generate_ot_additional_salary():
	# Gather the required Date details such as start date, and respective end date.
	start_date = add_to_date(getdate(), months=-1)
	end_date = get_end_date(start_date, 'monthly')['end_date']

	# Fetch payroll details from HR and Payroll Additional Settings
	overtime_component = frappe.db.get_single_value("HR and Payroll Additional Settings", 'overtime_additional_salary_component')
	working_day_overtime_rate = frappe.db.get_single_value("HR and Payroll Additional Settings", 'working_day_overtime_rate')
	day_off_overtime_rate = frappe.db.get_single_value("HR and Payroll Additional Settings", 'day_off_overtime_rate')
	public_holiday_overtime_rate = frappe.db.get_single_value("HR and Payroll Additional Settings", 'public_holiday_overtime_rate')

	# Get the OverTime Attendance for the date range
	attendance_list = frappe.db.sql("""
		SELECT
			*
		FROM
			`tabAttendance`
		WHERE
			attendance_date between '{start_date}' and '{end_date}'
			AND status = "Present" AND roster_type = "Over-Time" AND docstatus = 1
		GROUP BY
			employee, attendance_date
	""".format(start_date = cstr(start_date), end_date = cstr(end_date)), as_dict=1)

	if attendance_list and len(attendance_list) > 0:
		for attendance_doc in attendance_list:
			process_attendance_for_ot_additional_salary(attendance_doc, overtime_component, working_day_overtime_rate, day_off_overtime_rate, public_holiday_overtime_rate, end_date)

def process_attendance_for_ot_additional_salary(attendance_doc, overtime_component, working_day_overtime_rate, day_off_overtime_rate, public_holiday_overtime_rate, end_date):
	"""
	This function creates an additional salary document for a given by specifying the salary component for overtime set in the HR and Payroll Additional Settings,
	by obtaining the details from Attendance where the roster type is set to Over-Time.

	The over time rate is fetched from the project which is linked with the shift the employee was working in.
	The over time rate is calculated by multiplying the number of hours of the shift with the over time rate for the project.

	In case of no overtime rate is set for the project, overtime rates are fetched from HR and Payroll Additional Settings.
	Amount is calucated and additional salary is created as:
	1. If employee has an existing basic schedule on the same day - working day rate is applied
	2. Working on a holiday of type "weekly off: - day off rate is applied.
	3. Working on a holiday of type non "weekly off" - public/additional holiday.

	Args:
		doc: The attendance document

	"""
	roster_type_overtime = "Over-Time"

	days_of_week = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

	# Check if attendance is for roster type: Over-Time
	if attendance_doc.roster_type == roster_type_overtime:

		payroll_date = cstr(attendance_doc.attendance_date)

		overtime_duration = attendance_doc.working_hours
		project_has_overtime_rate = False
		project_overtime_rate = 0

		if attendance_doc.operations_shift:
			# Fetch project and duration of the shift employee worked in operations shift
			project, overtime_duration = frappe.db.get_value("Operations Shift", attendance_doc.operations_shift, ["project", "duration"])
			# Fetch overtime details from project
			project_has_overtime_rate, project_overtime_rate = frappe.db.get_value("Project", {'name': project}, ["has_overtime_rate", "overtime_rate"])

		# If project has a specified overtime rate, calculate amount based on overtime rate and create additional salary
		if project_has_overtime_rate:
			if project_overtime_rate > 0:
				amount = round(project_overtime_rate * overtime_duration, 3)
				notes = f"Attendance: {attendance_doc.name} \nProject: {project} \nCalculated based on ot rate set for the project\nProject ot rate: {project_overtime_rate} \n\n"
				create_additional_salary(attendance_doc.employee, amount, overtime_component, end_date, notes)
			else:
				error_msg = _("Overtime rate must be greater than zero for project: {project}".format(project=project))
				frappe.log_error(title='OT Additional Salary - Attendance {0}'.format(attendance_doc.name), message=error_msg)

		# If no overtime rate is specified, follow labor law => (Basic Hourly Wage * number of worked hours * 1.5)
		else:
			# Fetch assigned shift, basic salary  and holiday list for the given employee
			assigned_shift, holiday_list = frappe.db.get_value("Employee", {'employee': attendance_doc.employee}, ["shift", "holiday_list"])
			basic_salary = get_salary_amount(attendance_doc.employee)
			if assigned_shift:
				# Fetch duration of the shift employee is assigned to
				assigned_shift_duration = frappe.db.get_value("Operations Shift", assigned_shift, ["duration"])

				if basic_salary and basic_salary > 0:
					# Compute hourly wage
					daily_wage = round(basic_salary/30, 3)
					hourly_wage = round(daily_wage/assigned_shift_duration, 3)

					# Check if a OverTime schedule exists for the employee in the attendance date
					if frappe.db.exists("Employee Schedule", {'employee': attendance_doc.employee, 'date': attendance_doc.attendance_date, 'employee_availability': "Working", 'roster_type': roster_type_overtime}):

						if working_day_overtime_rate > 0:

							# Compute amount as per working day rate
							amount = round(hourly_wage * overtime_duration * working_day_overtime_rate, 3)
							notes = f"Attendance: {attendance_doc.name} \nCalculated based on working day rate => Basic hourly wage*Duration of worked hours*Working day overtime rate => {hourly_wage}*{overtime_duration}*{working_day_overtime_rate} = {amount} \n\n"
							create_additional_salary(attendance_doc.employee, amount, overtime_component, end_date, notes)
						else:
							error_msg = _("No Working Day overtime rate set in HR and Payroll Additional Settings.")
							frappe.log_error(message=error_msg, title='OT Additional Salary - Attendance {0}'.format(attendance_doc.name))

					# Check if attendance date falls in a holiday list
					elif holiday_list:

						# Pass last parameter as "False" to get weekly off days
						holidays_weekly_off = get_holidays_for_employee(attendance_doc.employee, attendance_doc.attendance_date, attendance_doc.attendance_date, False, False)

						# Pass last paramter as "True" to get non weekly off days, ie, public/additional holidays
						holidays_public_holiday = get_holidays_for_employee(attendance_doc.employee, attendance_doc.attendance_date, attendance_doc.attendance_date, False, True)

						# Check for weekly off days length and if description of day off is set as one of the weekdays. (By default, description is set to a weekday name)
						if len(holidays_weekly_off) > 0 and holidays_weekly_off[0].description in days_of_week:

							if day_off_overtime_rate > 0:
								# Compute amount as per day off rate
								amount = round(hourly_wage * overtime_duration * day_off_overtime_rate, 3)
								notes = f"Attendance: {attendance_doc.name} \nCalculated based on day off rate => Basic hourly wage*Duration of worked hours*Day off overtime rate => {hourly_wage}*{overtime_duration}*{day_off_overtime_rate} = {amount} \n\n"
								create_additional_salary(attendance_doc.employee, amount, overtime_component, end_date, notes)
							else:
								error_msg = _("No Day Off overtime rate set in HR and Payroll Additional Settings.")
								frappe.log_error(message=error_msg, title='OT Additional Salary - Attendance {0}'.format(attendance_doc.name))

						# Check for weekly off days set to "False", ie, Public/additional holidays in holiday list
						elif len(holidays_public_holiday) > 0:

							if public_holiday_overtime_rate > 0:
								# Compute amount as per public holiday rate
								amount = round(hourly_wage * overtime_duration * public_holiday_overtime_rate, 3)
								notes = f"Attendance: {attendance_doc.name} \nCalculated based on day off rate => Basic hourly wage*Duration of worked hours*Public holiday overtime rate => ({hourly_wage}*{overtime_duration}*{public_holiday_overtime_rate}={amount})\n\n"
								create_additional_salary(attendance_doc.employee, amount, overtime_component, end_date, notes)
							else:
								error_msg = _("No Public Holiday overtime rate set in HR and Payroll Additional Settings.")
								frappe.log_error(message=error_msg, title='OT Additional Salary - Attendance {0}'.format(attendance_doc.name))
					else:
						error_msg = _("No basic Employee Schedule or Holiday List found for employee: {employee}".format(employee=attendance_doc.employee))
						frappe.log_error(message=error_msg, title='OT Additional Salary - Attendance {0}'.format(attendance_doc.name))
				else:
					error_msg = _("Basic Salary not set for employee: {employee} in the employee record.".format(employee=attendance_doc.employee))
					frappe.log_error(message=error_msg, title='OT Additional Salary - Attendance {0}'.format(attendance_doc.name))
			else:
				error_msg = _("Shift not set for employee: {employee} in the employee record.".format(employee=attendance_doc.employee))
				frappe.log_error(message=error_msg, title='OT Additional Salary - Attendance {0}'.format(attendance_doc.name))

def generate_sick_leave_deduction():
	# Gather the required Date details such as start date, and respective end date.
	start_date = add_to_date(getdate(), months=-1)
	end_date = get_end_date(start_date, 'monthly')['end_date']
	# Get the OverTime Attendance for the date range
	leave_list = frappe.db.sql("""
		select
			la.name, la.employee, la.leave_type, la.total_leave_days, lt.one_fm_paid_sick_leave_deduction_salary_component
		from
			`tabLeave Application` la, `tabLeave Type` lt
		where
			(
				la.from_date between '{start_date}' and '{end_date}'
				or
				la.to_date between '{start_date}' and '{end_date}'
				or
				(
					la.from_date < '{start_date}' and la.to_date > '{end_date}'
				)
			)
			and
				lt.one_fm_is_paid_sick_leave = 1
			and
				lt.name = la.leave_type
			and
				la.status = 'Approved'
 		group by
			employee, from_date
	""".format(start_date = cstr(start_date), end_date = cstr(end_date)), as_dict=1)

	if leave_list and len(leave_list) > 0:
		for leave in leave_list:
			deduct_for_paid_sick_leave(leave, end_date)

def deduct_for_paid_sick_leave(doc, end_date):
	salary = get_salary_amount(doc.employee)
	daily_rate = salary/30
	from hrms.hr.doctype.leave_application.leave_application import get_leave_details
	leave_details = get_leave_details(doc.employee, end_date)
	curr_year_applied_days = 0
	if doc.leave_type in leave_details['leave_allocation'] and leave_details['leave_allocation'][doc.leave_type]:
		curr_year_applied_days = leave_details['leave_allocation'][doc.leave_type]['leaves_taken']
	if curr_year_applied_days == 0:
		curr_year_applied_days = doc.total_leave_days

	leave_payment_breakdown = get_leave_payment_breakdown(doc.leave_type)

	total_payment_days = 0
	if leave_payment_breakdown:
		threshold_days = 0
		for payment_breakdown in leave_payment_breakdown:
			payment_days = 0
			threshold_days += payment_breakdown.threshold_days
			if total_payment_days < doc.total_leave_days:
				if curr_year_applied_days >= threshold_days and (curr_year_applied_days - doc.total_leave_days) < threshold_days:
					payment_days = threshold_days - (curr_year_applied_days-doc.total_leave_days) - total_payment_days
				elif curr_year_applied_days <= threshold_days: # Gives true this also doc.total_leave_days <= threshold_days:
					payment_days = doc.total_leave_days - total_payment_days
				if payment_days > 0:
					create_additional_salary_for_paid_sick_leave(doc, daily_rate, salary, payment_days, end_date, payment_breakdown)
				total_payment_days += payment_days

		if total_payment_days < doc.total_leave_days and doc.total_leave_days-total_payment_days > 0:
			payment_days = doc.total_leave_days-total_payment_days
			if payment_days > 0:
				create_additional_salary_for_paid_sick_leave(doc, daily_rate, salary, payment_days, end_date)

def create_additional_salary_for_paid_sick_leave(doc, daily_rate, salary, payment_days, end_date, payment_breakdown=False):
	deduction_percentage = 1
	salary_component = doc.one_fm_paid_sick_leave_deduction_salary_component
	if payment_breakdown:
		deduction_percentage = payment_breakdown.salary_deduction_percentage/100
		salary_component = payment_breakdown.salary_component
	amount = payment_days*daily_rate*deduction_percentage
	if amount > 0:
		deduction_notes = """
			Leave Application: <b>{0}</b><br>
			Employee Salary: <b>{1}</b><br>
			Daily Rate: <b>{2}</b><br>
			Deduction Days Number: <b>{3}</b><br>
			Deduction Percent: <b>{4}%</b><br/>
			Deduct Amount: <b>{5}</b><br/><br/>
		""".format(doc.name, salary, daily_rate, payment_days, deduction_percentage*100, amount)
		create_additional_salary(doc.employee, amount, salary_component, end_date, deduction_notes)


def get_current_schedules(employee, log_type=None):
	# check if employee has logs in
	# Employee Checkin, Shift Request, Shift Permission
	# Attendance Request, Leaves
	employee_doc = frappe.db.get_value("Employee", employee, ['name', 'holiday_list'])
	start_date = str(getdate())
	shift_exists = get_current_shift(employee)
	if shift_exists['type'] == "On Time":
		curr_shift = shift_exists['data']
	# check day off
	if frappe.db.exists('Employee Schedule', {
			'employee':employee,
			'date':start_date,
			'employee_availability':'Day Off'
			}
		):
		return False

	# check holiday
	if get_holiday_today(start_date).get(employee_doc.holiday_list):
		return False

	if curr_shift:
		# check for leaves
		if frappe.db.sql(f"""
				SELECT name, employee FROM `tabLeave Application`
				WHERE employee='{employee}' AND status IN ('Open', 'Approved')
				AND '{start_date}' BETWEEN from_date AND to_date;
			""", as_dict=1):
			return False
		# check for shift permission:
		if frappe.db.exists('Shift Permission', {
			'employee':employee,
			'assigned_shift': curr_shift.name,
			'log_type':log_type
			}):
			return False

		# check for shift request:
		if frappe.db.sql(f"""
				SELECT name, employee FROM `tabShift Request`
				WHERE employee='{employee}' AND docstatus=1
				AND '{start_date}' BETWEEN from_date AND to_date;
			""", as_dict=1):
			return False
		# check attendance request
		if frappe.db.sql(f"""
				SELECT name, employee FROM `tabAttendance Request`
				WHERE employee='{employee}' AND docstatus=1
				AND '{start_date}' BETWEEN from_date AND to_date;
			""", as_dict=1):
			return False
		# check employee checkin
		if frappe.db.exists('Employee Checkin', {
			'employee':employee,
			'shift_assignment': curr_shift.name,
			'log_type':log_type
			}):
			return False
		return True
	else:
		return False


def notify_approver_about_pending_shift_request(is_scheduled_event=True):
	"""
	Args:
		is_scheduled_event -> Boolean (Default True) If method is triggered from anywhere else than the scheduled event, Pass "False" to avoid email trigger check from "ONEFM General Setting"
	"""
	date_time = datetime.strptime(now(), '%Y-%m-%d %H:%M:%S.%f')
	one_hour = date_time + timedelta(minutes=60)

	pending_shift_request = frappe.db.sql("""
										SELECT sr.name, employee_name, sr.custom_reports_to_user, sr.custom_project_manager_user 
										FROM `tabShift Request` sr 
										LEFT JOIN `tabOperations Shift` os ON sr.operations_shift = os.name
										WHERE sr.workflow_state = 'Pending Approval' 
										AND sr.from_date = %s
										AND os.start_time BETWEEN %s AND %s
										""", (date_time.date(), date_time.time(), one_hour.time()), as_dict=1)
	if pending_shift_request:
		data_dict = dict()
		for obj in pending_shift_request:
			user_key = obj.get("custom_reports_to_user") or obj.get("custom_project_manager_user")
			if user_key:
				data_dict.setdefault(user_key, []).append({
					obj.get("employee_name"): get_url_to_form("Shift Request", obj.get("name"))
				})

		for key, value in data_dict.items():
			title = "Pending Shift Request for upcoming shift"
			msg = frappe.render_template('one_fm/templates/emails/notify_shift_request_approver.html', context={"data": value})
			sendemail(recipients=key, subject=title, content=msg, is_scheduler_email=is_scheduled_event)
