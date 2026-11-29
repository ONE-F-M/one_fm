# Right after the Leave Application is cancelled (the ledger reversal stays in on_cancel): puts the
# employee back to Active, hands duties back from the reliever, cancels the attendance, notifies the
# employee's side and the approver, and clears the out-of-office and calendar entry. An error here
# halts the process; fix the cause and use Retry. The Info comment below marks a finished run, so
# Retry never repeats the emails and the other updates once they all went through.
from frappe.utils import get_date_str, get_url_to_form, getdate

from one_fm.one_fm.doctype.roster_employee_actions.roster_employee_actions import create_annual_leave_reliever_actions
from one_fm.processor import sendemail
from one_fm.utils import cancel_calendar_event, disable_out_of_office

DONE = "Leave cancellation updates applied"

if not frappe.db.exists("Comment", {"reference_doctype": doc.doctype, "reference_name": doc.name, "comment_type": "Info", "content": DONE}):
	employee = frappe.get_doc("Employee", doc.employee)

	# The employee is back at work when an annual leave is cancelled while it is running; any other
	# leave that had already started is also released.
	if doc.status == "Cancelled" and doc.leave_type == "Annual Leave" and getdate(doc.from_date) <= getdate() <= getdate(doc.to_date):
		employee.status = "Active"
		employee.save()
	if getdate(doc.from_date) < getdate():
		frappe.db.set_value("Employee", doc.employee, "status", "Active")

	# Hajj leave cancelled: the employee has not been to Hajj.
	if doc.leave_type and frappe.db.get_value("Leave Type", doc.leave_type, "one_fm_is_hajj_leave") == 1:
		frappe.db.set_value("Employee", doc.employee, "went_to_hajj", False)

	if doc.custom_reliever_ and frappe.db.exists("Reliever Assignment", {"name": doc.name}):
		from one_fm.overrides.leave_application import reassign_responsibilities

		frappe.enqueue(reassign_responsibilities, leave_application=doc.name)
	if frappe.db.exists("Employee Schedule", {"leave_application": doc.name, "is_annual_leave_reliever": 1}):
		frappe.enqueue(create_annual_leave_reliever_actions, leave_application=doc.name, enqueue_after_commit=True)

	frappe.get_doc("Leave Application", doc.name).cancel_attendance()

	# Tell the approver the leave was cancelled.
	employee_info = frappe.db.get_value("Employee", doc.employee, ["employee_name_in_arabic"], as_dict=1)
	approver_info = frappe.db.get_value("Employee", {"user_id": doc.leave_approver}, ["employee_name_in_arabic", "prefered_email"], as_dict=1)
	employee_arabic_name = employee_info.get("employee_name_in_arabic") if employee_info else ""
	approver_arabic_name = approver_info.get("employee_name_in_arabic") if approver_info else ""
	header_eng = "Leave Cancellation Notification \u2013 " + (doc.employee_name or "")
	header_arabic = "\u0625\u0634\u0639\u0627\u0631 \u0625\u0644\u063a\u0627\u0621 \u0627\u0644\u0625\u062c\u0627\u0632\u0629 - " + (employee_arabic_name or "")
	args = frappe._dict({
		"doc_name": doc.name,
		"doc_type": doc.doctype,
		"header_eng": header_eng,
		"header_arabic": header_arabic,
		"approver_name_eng": doc.leave_approver_name,
		"approver_name_arabic": approver_arabic_name,
		"employee_name_eng": doc.employee_name,
		"employee_name_arabic": employee_arabic_name,
		"employee_id": doc.employee,
		"leave_type_eng": doc.leave_type,
		"from_date": doc.from_date,
		"to_date": doc.to_date,
		"total_leave_days": doc.total_leave_days,
		"date_of_application": doc.posting_date,
		"date_of_cancellation": get_date_str(getdate(doc.modified)),
		"reason_of_cancellation": doc.custom_reason_for_cancel,
		"doc_link": get_url_to_form("Leave Application", doc.name),
	})
	approver_email = approver_info.get("prefered_email") if approver_info else None
	sendemail(
		sender=frappe.get_value("Email Account", filters={"default_outgoing": 1}, fieldname="email_id") or None,
		recipients=list(set(filter(None, [approver_email]))),
		message=frappe.render_template("one_fm/templates/emails/leave_cancellation_email.html", args),
		subject=header_arabic + " | " + header_eng,
		delayed=False,
		is_scheduler_email=False,
		is_external_mail=True,
	)

	frappe.enqueue(disable_out_of_office, employee_email=employee.user_id, queue="short", timeout=1200, is_async=True)
	frappe.enqueue(cancel_calendar_event, employee_email=employee.user_id, leave_application_name=doc.name, queue="short", timeout=1200, is_async=True)

	doc.add_comment("Info", DONE)
