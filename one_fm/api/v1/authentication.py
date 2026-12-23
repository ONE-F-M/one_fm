import frappe
import pyotp
from frappe.utils import getdate, cstr, strip_html, cint, get_datetime
from frappe.twofactor import get_otpsecret_for_, confirm_otp_token, get_email_subject_for_2fa,get_email_body_for_2fa, ExpiredLoginException
from one_fm.sms_utils import process_2fa_for_sms
from frappe.integrations.oauth2 import get_token
from frappe.core.doctype.user.user import generate_keys, test_password_strength
from frappe.utils.background_jobs import enqueue
from frappe.core.doctype.sms_settings.sms_settings import send_sms
from frappe.frappeclient import FrappeClient
from frappe.utils import now_datetime
from six import iteritems
from frappe import _
import requests, json
from urllib.parse import urlencode
from frappe.utils.password import update_password as _update_password
from twilio.rest import Client as TwilioClient
from one_fm.api.v1.utils import response, get_current_user_details
from one_fm.processor import sendemail, send_whatsapp

# How many wrong verification codes are tolerated before the reset token is revoked,
# and how long the per-token attempt counter lives in the cache.
MAX_OTP_ATTEMPTS = 3
MAX_OTP_ATTEMPT_TTL = 900

# One reset code per employee per this many seconds, whatever the delivery method.
FORGOT_PASSWORD_WINDOW = 60

@frappe.whitelist(allow_guest=True)
def login(client_id: str = None, grant_type: str = None, employee_id: str = None, password: str = None) -> dict:
	""" This method logs in the user provided appropriate paramaters.

	Args:
		client_id (str): Can be found in Social Login Key doctype.
		grant_type (str): password
		employee_id (str): Employee Id of user
		password (str): Erpnext Password

	Returns:
		response (dict): {
			message (str): Brief message indicating the response.
			data (dict): { 
				access_token (str), 
				expires_in (int), 
				token_type (str) -> "Bearer", 
				scope (str), 
				refresh_token (str), 
				name (str), 
				employee_id (str), 
				employee_name (str), 
				image (str), 
				enrolled (int) -> 0/1,
				registered (int) -> 0/1,  
				designation (str), 
				roles (List[str]), 
				supervisor (int) -> 0/1
			}
			error (str)[Optional]: Any error response provided by server. 
		}
	"""
	if not client_id:
		return response("Bad Request", 400, None, "Client ID is missing. Please enter a valid Client ID.")
	
	if not grant_type:
		return response("Bad Request", 400, None, "Grant type is missing. Please specify the grant type.")
	
	if not employee_id:
		return response("Bad Request", 400, None, "Please enter your Employee ID.")
	
	if not password:
		return response("Bad Request", 400, None, "Please enter your password.")

	if not isinstance(client_id, str):
		return response("Bad Request", 400, None, "Invalid Client ID format.")
	
	if not isinstance(grant_type, str):
		return response("Bad Request", 400, None, "Invalid grant type format.")
	
	if not isinstance(employee_id, str):
		return response("Bad Request", 400, None, "Invalid Employee ID format. Please enter a valid value.")

	if not isinstance(password, str):
		return response("Bad Request", 400, None, "Invalid password format. Please enter a valid value.")

	
	try:
		site = frappe.utils.cstr(frappe.local.conf.app_url) if frappe.local.conf.app_url else "http://127.0.0.1:8000"
		if site.endswith('/'):
			site = site[:-1]
		username =  frappe.db.get_value("Employee", {'employee_id': employee_id}, 'user_id')
		
		if not username:
			return response("Unauthorized", 401, None, "Employee ID not found. Please check and try again.")
		
		args = {
			'client_id': client_id,
			'grant_type': grant_type,
			'username': username,
			'password': password
		}
		headers = {'Accept': 'application/json'}
		session = requests.Session()
		auth_api = site + "api/method/frappe.integrations.oauth2.get_token"
		auth_api_response = session.post(
			auth_api,
			data=args, headers=headers
		)

		if auth_api_response.status_code == 200:
			
			frappe_client = FrappeClient(site[:-1], username=username, password=password)
			user, user_roles, user_employee =  frappe_client.get_api("one_fm.api.v1.utils.get_current_user_details")
			result = auth_api_response.json()
			result.update(user_employee)
			result.update({"roles": user_roles})
			if "Operations Manager" in user_roles or "Projects Manager" in user_roles or "Site Supervisor" in user_roles:
				result.update({"supervisor": 1})
			else:
				result.update({"supervisor": 0})

			return response("Success", 200, result)
		
		else:
			raw_error = json.loads(auth_api_response.content)
			if "message" in list(raw_error.keys()):
				return response("Bad Request", auth_api_response.status_code, None, raw_error['message'])
			
			return response("Bad Request", auth_api_response.status_code, None, json.loads(auth_api_response.content))

	except Exception as error:
		frappe.log_error(title="API Login", message=frappe.get_traceback())
		return response("Internal Server Error", 500, None, error)

@frappe.whitelist(allow_guest=True)  # nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
def forgot_password(employee_id: str = None, otp_source: str = None, is_new: int = 0) -> dict:
	"""Sends an OTP to mobile number assosciated with user.	

	Args:
		employee_id (str, optional): Employee ID of the user.
		otp_source (str, optional): OTP method to be used => sms/email/whatsapp.

	Returns:
		response (dict): {
			message (str): Brief message indicating the response.
			data (str): Password reset instructions sent via the otp source.
			error (str)[Optional]: Any error response provided by server. 
		}
	"""

	if not employee_id:
		return response(_("Missing Employee ID"), 400, None,
			_("Please enter your Employee ID."))

	if not otp_source:
		return response(_("Missing Delivery Method"), 400, None,
			_("Please select where you want the code sent: SMS, Email, or WhatsApp."))

	if not isinstance(employee_id, str):
		return response(_("Invalid Employee ID"), 400, None,
			_("Please enter a valid Employee ID."))

	if not isinstance(otp_source, str):
		return response(_("Invalid Delivery Method"), 400, None,
			_("Please select a valid option: SMS, Email, or WhatsApp."))

	formatted_otp_source = otp_source.lower()

	if formatted_otp_source not in ["sms", "email", "whatsapp"]:
		return response(_("Invalid Delivery Method"), 400, None,
			_("Please select a valid option: SMS, Email, or WhatsApp."))

	window_key = None

	try:
		employee_user_id =  frappe.get_value("Employee", {'employee_id': employee_id}, 'user_id')

		if not employee_user_id:
			return response(_("Account Not Found"), 404, None,
				_("No account found for Employee ID {0}. Please check and try again.").format(employee_id))

		# Check for phone number if otp source is 'sms' or 'whatsapp'
		if formatted_otp_source in ("sms", "whatsapp"):
			target_user = frappe.db.get_value('User', employee_user_id, ['phone', 'mobile_no'], as_dict=1)
			phone = target_user.mobile_no or target_user.phone

			if not phone:
				return response(_("No Phone Number"), 400, None,
					_("No phone number is registered on your account. Please choose Email "
					  "instead, or contact the IT Helpdesk to add your number."))

		if formatted_otp_source == "email" and not frappe.db.get_value("Employee", {"user_id": employee_user_id}, "personal_email"):
			return response(_("No Email Address"), 400, None,
				_("No personal email is registered on your account. Please choose SMS or WhatsApp "
				  "instead, or contact the IT Helpdesk to add your email."))

		# make_key adds the site prefix; SET NX lets only one of several parallel requests through.
		limit_key = frappe.cache.make_key(f"forgot_password_otp:{employee_user_id}")
		if not frappe.cache.set(limit_key, 1, ex=FORGOT_PASSWORD_WINDOW, nx=True):  # nosemgrep: frappe-semgrep-rules.rules.frappe-cache-breaks-multitenancy
			seconds_left = frappe.cache.ttl(limit_key)
			if not seconds_left or seconds_left < 1:
				seconds_left = FORGOT_PASSWORD_WINDOW
			return response(_("Too Many Requests"), 429, None,
				_("A code was sent less than a minute ago. Please wait {0} seconds and try again.").format(seconds_left))
		window_key = limit_key

		otp_secret = get_otpsecret_for_(employee_user_id)
		token = int(pyotp.TOTP(otp_secret).now())
		tmp_id = frappe.generate_hash(length=8)
		cache_2fa_data(employee_user_id, token, otp_secret, tmp_id)
		
		if formatted_otp_source == "sms":
			verification_obj = process_2fa_for_sms(employee_user_id, token, otp_secret)
			if not verification_obj["token_delivery"]:
				frappe.cache.delete(window_key)
				return response(_("SMS Not Sent"), 503, None,
					_("We could not send the code by SMS. Please choose Email or WhatsApp, or contact the IT Helpdesk."),
					"SMS_NOT_SENT")
			
		elif formatted_otp_source == "email":
			verification_obj = process_2fa_for_email(employee_user_id, token, otp_secret)
			
		elif formatted_otp_source == "whatsapp":
			verification_obj = process_2fa_for_whatsapp(employee_user_id, token, otp_secret)
		
		password_token = frappe.get_doc({
			"doctype":"Password Reset Token",
			"user":employee_user_id,
			"status": 'Inactive',
			"temp_id":tmp_id,
			"new_password": 1 if is_new else 0
		}).insert(ignore_permissions=True)

		result = {
			"message": "Password reset instructions sent via {otp_source}".format(otp_source=otp_source),
			"temp_id": tmp_id
		}

		return response("Success", 201, result)

	except Exception as error:
		if window_key:
			# The send failed, so do not make the employee wait a minute to retry.
			frappe.cache.delete(window_key)
		frappe.log_error(
			title=f"Mobile API: authentication.forgot_password | {employee_id}",
			message=frappe.get_traceback(),
		)
		frappe.db.commit()
		return response(_("Something Went Wrong"), 500, None,
			strip_html(cstr(error)) or type(error).__name__)


@frappe.whitelist(allow_guest=True)
def verify_otp(otp, temp_id):
	"""
	verifies the OTP entered by the employee

	params
	otp
	temp_id


	returns
	status of the OTP entered 
	"""
	try:
		if not otp:
			return response(_("Missing Verification Code"), 400, None,
				_("Please enter the verification code that was sent to you."))

		if not temp_id:
			return response(_("Session Expired"), 400, None,
				_("Your verification session has expired. Please request a new code."))

		#  get password reset
		password_token = frappe.db.get_value(
			"Password Reset Token",
			{"temp_id":temp_id},
			['name', 'status', 'expiration_time'],
			as_dict=1
		)
		if not password_token:
			return response(_("Session Expired"), 400, None,
				_("Your verification session has expired. Please request a new code."))

		if password_token.status == "Revoked":
			return response(_("Session Expired"), 400, None,
				_("Your verification session has expired. Please request a new code."))

		if password_token.expiration_time and now_datetime() > get_datetime(password_token.expiration_time):
			frappe.db.set_value("Password Reset Token", {"temp_id":temp_id}, "status", "Revoked")
			return response(_("Code Expired"), 400, None,
				_("Your verification code has expired. Please request a new code."))

		login_manager = frappe.local.login_manager
		check_otp = confirm_otp_token(login_manager, otp, temp_id)

		attempts_key = f"otp_attempts:{temp_id}"

		if check_otp:
			frappe.cache.delete_value(attempts_key)
			frappe.db.set_value("Password Reset Token", {"temp_id":temp_id}, "status", "Active")
			return response ("success", 200, {
				"password_token":password_token.name,
				"message":"OTP verified successfully!"})

		# A single mistyped digit used to revoke the token outright, forcing the employee
		# to restart the whole flow with no explanation - the most common reason a reset
		# is abandoned half way and the employee ends up locked out believing they reset
		# their password. Give them a few tries, and say how many are left.
		attempts = cint(frappe.cache.get_value(attempts_key)) + 1
		frappe.cache.set_value(attempts_key, attempts, expires_in_sec=MAX_OTP_ATTEMPT_TTL)
		remaining = MAX_OTP_ATTEMPTS - attempts

		if remaining <= 0:
			frappe.cache.delete_value(attempts_key)
			frappe.db.set_value("Password Reset Token", {"temp_id":temp_id}, "status", "Revoked")
			return response(_("Too Many Attempts"), 400, None,
				_("Too many incorrect codes were entered. Please request a new code."))

		return response(_("Incorrect Code"), 400, None,
			_("Incorrect verification code. You have {0} attempt(s) left.").format(remaining))
	except ExpiredLoginException:
		return response(_("Code Expired"), 400, None,
			_("Your verification code has expired. Please request a new code."))
	except Exception as e:
		frappe.log_error(
			title=f"Mobile API: authentication.verify_otp | {frappe.session.user}",
			message=frappe.get_traceback(),
		)
		frappe.db.commit()
		return response(_("Something Went Wrong"), 500, None,
			strip_html(cstr(e)) or type(e).__name__)


def _password_strength_error(user, new_password):
	"""Set the 400 WEAK_PASSWORD response and return True when new_password fails the password policy."""
	user_data = frappe.db.get_value(
		"User", user,
		["first_name", "middle_name", "last_name", "email", "birth_date"]
	)
	result = test_password_strength(new_password, user_data=user_data)
	if result and result.get("feedback", {}).get("password_policy_validation_passed") is False:
		feedback = result["feedback"]
		response(_("Weak Password"), 400, {"feedback": feedback},
			feedback.get("warning") or _("Your password is too weak. Please choose a stronger password."),
			error_code="WEAK_PASSWORD")
		return True
	return False


def _revoke_mobile_tokens(user):
	"""Revoke the user's active OneFM mobile app OAuth tokens."""
	onefm_client = frappe.db.get_value("OAuth Client", {"app_name": "OneFM"}, "client_id")
	if onefm_client:
		frappe.db.set_value(
			"OAuth Bearer Token",
			{"user": user, "client": onefm_client, "status": "Active"},
			"status", "Revoked"
		)


@frappe.whitelist(allow_guest=True)
def change_password(employee_id: str, new_password: str, password_token: str):
	"""
	Params: 
	Employee ID: The ID of the employee
	new_password: new password to update
	password_token: will be used to verify the password reset and user
	"""
	try:
		if not new_password:
			return response(_("Missing Password"), 400, None,
				_("Please enter your new password."))

		employee_user = frappe.get_value("Employee", {'employee_id':employee_id}, ["user_id"])
		if not employee_user:
			return response(_("Account Not Found"), 404, None,
				_("No account found for Employee ID {0}. Please check and try again.").format(employee_id))

		password_token_info = frappe.db.get_value(
			"Password Reset Token",
			{"name":password_token},
			['name', 'status', 'expiration_time', 'user', 'new_password'],
			as_dict=1
		)
		if not password_token_info:
			return response(_("Session Expired"), 400, None,
				_("Your password reset session has expired. Please request a new code."))

		if (employee_user!=password_token_info.user):
			return response(_("Wrong Account"), 400, None,
				_("This password reset code was issued for a different account. "
				  "Please request a new code."))
		elif password_token_info.status != "Active":
			return response(_("Session Expired"), 400, None,
				_("Your password reset session has expired. Please request a new code."))

		if _password_strength_error(employee_user, new_password):
			return

		_update_password(employee_user, new_password, logout_all_sessions=True)
		frappe.db.set_value("Password Reset Token", password_token, "status", "Revoked")

		_revoke_mobile_tokens(employee_user)

		if password_token_info.new_password:
			frappe.db.set_value("Employee", {"employee_id":employee_id}, "registered", 1)
		return response ("Success", 200, {
			"message": "Password reset successful! Please login with your new password."
		}, "")
	except Exception as e:
		frappe.log_error(
			title=f"Mobile API: authentication.change_password | {employee_id}",
			message=frappe.get_traceback(),
		)
		frappe.db.commit()
		return response(_("Something Went Wrong"), 500, None,
			strip_html(cstr(e)) or type(e).__name__)


@frappe.whitelist(methods=["POST"])
def update_own_password(current_password: str, new_password: str):
	"""Change the session user's password after checking the current one."""
	user = frappe.session.user
	try:
		if not user or user == "Guest":
			return response(_("Forbidden"), 403, None,
				_("Please sign in to change your password."))

		if frappe.db.exists("Employee", {"user_id": user, "is_store_reviewer": 1}):
			return response(_("Not Allowed"), 403, None, _("Password change is turned off for this account."))

		if not current_password:
			return response(_("Missing Password"), 400, None,
				_("Please enter your current password."), error_code="WRONG_CURRENT_PASSWORD")

		if not new_password:
			return response(_("Missing Password"), 400, None,
				_("Please enter your new password."))

		try:
			frappe.utils.password.check_password(user, current_password)
		except frappe.AuthenticationError:
			return response(_("Wrong Password"), 400, None,
				_("Your current password is incorrect."), error_code="WRONG_CURRENT_PASSWORD")

		if _password_strength_error(user, new_password):
			return

		_update_password(user, new_password, logout_all_sessions=True)
		_revoke_mobile_tokens(user)

		return response("Success", 200, {
			"message": _("Password changed successfully.")
		}, "")
	except Exception as e:
		frappe.log_error(
			title=f"Mobile API: authentication.update_own_password | {user}",
			message=frappe.get_traceback(),
		)
		return response(_("Something Went Wrong"), 500, None,
			strip_html(cstr(e)) or type(e).__name__)


@frappe.whitelist(methods=["POST"])
def logout():
	"""Revoke the session user's OneFM mobile app tokens; Frappe refuses a Guest caller before this runs."""
	_revoke_mobile_tokens(frappe.session.user)
	return response("Success", 200, {"message": _("Signed out.")})


def update_password(otp, id, employee_id, new_password):
	"""
	Params: 
	otp: OTP received via SMS
	id: Temp Id returned in forgot_password call response
	employee_id 
	new_password : new password to update
	"""
	try:
		login_manager = frappe.local.login_manager
		if not confirm_otp_token(login_manager, otp, id):
			# This return used to sit outside the OTP check, so a wrong or expired code
			# still answered "Password Updated!" while the password was never written -
			# the employee then believes the reset worked and keeps failing to log in.
			return response(_("Incorrect Code"), 400, None,
				_("Incorrect verification code. Please check and enter the correct code."))

		user_id = frappe.get_value("Employee", {'employee_id':employee_id}, ["user_id"])
		if not user_id:
			return response(_("Account Not Found"), 404, None,
				_("No account found for Employee ID {0}. Please check and try again.").format(employee_id))

		_update_password(user_id, new_password)
		return {
			'message': _('Password Updated!')
		}
	except Exception as e:
		frappe.log_error(title="API Update password", message=frappe.get_traceback())
		return frappe.utils.response.report_error(e.http_status_code)

		
def cache_2fa_data(user, token, otp_secret, tmp_id):
	'''Cache and set expiry for data.'''
	# Temp password
	pwd = '12345'
	
	expiry_time = 1800
	
	frappe.cache().set(tmp_id + '_token', token)
	frappe.cache().expire(tmp_id + '_token', expiry_time)
	for k, v in iteritems({'_usr': user, '_pwd': pwd, '_otp_secret': otp_secret}):
		frappe.cache().set("{0}{1}".format(tmp_id, k), v)
		frappe.cache().expire("{0}{1}".format(tmp_id, k), expiry_time)

def process_2fa_for_whatsapp(user, token, otp_secret):
	'''Process sms method for 2fa.'''
	phone = frappe.db.get_value('User', user, ['phone', 'mobile_no'], as_dict=1)
	phone = phone.mobile_no or phone.phone
	status = send_token_via_whatsapp(otp_secret, token=token, phone_no=phone)
	verification_obj = {
		'token_delivery': status,
		'prompt': status and 'Enter verification code sent to {}'.format(phone[:4] + '******' + phone[-3:]),
		'method': 'SMS',
		'setup': status
	}
	return verification_obj

def send_token_via_whatsapp(otpsecret, token=None, phone_no=None):
  
	hotp = pyotp.HOTP(otpsecret)

	content_variables= {
		'1': hotp.at(int(token))
	}
	message = send_whatsapp(sender_id=phone_no,template_name='authentication_code', content_variables=content_variables)

	return True

def process_2fa_for_email(user, token, otp_secret, method='Email'):
	otp_issuer = frappe.db.get_value('System Settings', 'System Settings', 'otp_issuer_name')
	'''Process Email method for 2fa.'''
	subject = None
	message = None
	status = True
	prompt = ''
	'''Sending email verification'''
	prompt = _('Verification code has been sent to your registered email address.')
	status = send_token_via_email(user, token, otp_secret, otp_issuer, subject=subject, message=message)
	verification_obj = {
		'token_delivery': status,
		'prompt': status and prompt,
		'method': 'Email',
		'setup': status
	}
	return verification_obj

def send_token_via_email(user, token, otp_secret, otp_issuer, subject=None, message=None):
	'''Send token to user as email.'''
	user_email = frappe.db.get_value('Employee', {"user_id":user}, 'personal_email')
	if not user_email:
		return False
	hotp = pyotp.HOTP(otp_secret)
	otp = hotp.at(int(token))
	template_args = {'otp': otp, 'otp_issuer': otp_issuer}
	if not subject:
		subject = get_email_subject_for_2fa(template_args)
	if not message:
		message = get_email_body_for_2fa(template_args)

	email_args = {
		'recipients': user_email,
		'sender': None,
		'subject': subject,
		'message': message,
		'header': [_('Verfication Code'), 'blue'],
		'delayed': False,
		'is_external_mail': True
	}

	enqueue(method=sendemail, queue='short', timeout=300, event=None,
		is_async=True, job_name=None, now=False, **email_args)
	return True


def validate_employee_id(employee_id=None):
	"""
	params
	employee_id -  the id of the employee, e.g 2107042EG187

	returns
	name_in_arabic
	name_in_english
	the registration status of the employee
	client_id
	"""
	if employee_id is None:
		return response("Employee ID missing", 401, None, "Employee ID is required.")
	doc = frappe.get_doc("Employee", {"employee_id": employee_id})
	if not doc:
		return response("Employee not found", 404, None, "No account found for Employee ID.")
	registration_status = frappe.db.get_value("User", doc.user_id, "last_password_reset_date")
	client_id = frappe.db.get_value("OAuth Client", {"app_name": "OneFM" }, "client_id")
	data = {
		"name in arabic": doc.employee_name_in_arabic,
		"name in english": doc.employee_name,
		"is_registered": True if registration_status else False,
		"client_id": client_id,
		"is_enrolled": True if doc.enrolled else False,
		"is_registered": True if doc.registered else False
	}
	return response("Success", 200, data)

@frappe.whitelist()
def fetch_employee_checkin_list(from_date=None, to_date=None, limit=20, page_number=1):
	""""
	returns an array of check in objects which belongs to the logged in employee

	Params
	from_date - begining date
	to_date - ending date
	limit - paginated by how many objects
	page_number - page to jump to


	returns
	no_of_pages - Total number of pages based on the limit
	current_page
	data - array of paginated check in objects
	number_of_check_in - total number of check in objects
	
	"""
	try:
		user_id = frappe.session.user
		if user_id is None:
			return response("Invalid authentication credentials", 400, None, "Invalid authentication credentials")
		employee = frappe.get_doc("Employee", {"user_id": user_id})
		if employee is None:
			return response("No account found for Employee ID", 400)
		if not isinstance(page_number, int):
			return response("Invalid page number", 400, None, "Page number must be an integer value.")
		if not isinstance(limit, int):
			return response("Invalid page limit", 400, None, "Page limit must be an integer value.")
		if from_date is not None and to_date is None:
			to_date = from_date 
		if from_date is not None:
			try:
				from_date = getdate(from_date)
			except:
				from_date = None
		if to_date is not None:
			try:
				to_date = getdate(to_date)
			except:
				to_date = None
		if from_date and to_date:
			if from_date > to_date:
				return response("Bad request", 400, None, "From date cannot be greater than To date")
		check_list = frappe.db.get_list("Employee Checkin", filters={"employee": employee.name, "time": ["between", (from_date, to_date)]}, fields=["name", "time", "log_type"])
		if len(check_list) < 1:
			return response("No check-ins found in the selected date range", 200)
		no_of_pages = len(check_list) // limit if len(check_list) % limit == 0 and len(check_list) // limit > 0 else (len(check_list) // limit) + 1
		if page_number > no_of_pages or page_number < 1:
			return response("Page not found", 404, None, f"Enter a page number within 1 - {no_of_pages}")
		end = page_number * limit
		check_in = check_list[(end - limit): end]
		data = {
			"no_of_pages": no_of_pages,
			"current_page": page_number,
			"data": check_in,
			"number of checkin": len(check_list)
		}
		return response("Success", 200, data)
	except Exception as e:
		frappe.log_error(title="API Authentication", message=frappe.get_traceback())
		response("Internal Server Error", 500, None, str(e))

def new_forgot_password(employee_id=None):
	"""
	validates the employee_id and returns the employee_user_id, which will be used to generate OTP

	Params
	employee_id

	returns
	employee_user_id
	
	"""
	if not employee_id:
		return response("Bad Request", 400, None, "Employee ID is required. Please enter your Employee ID.")

	employee_user_id =  frappe.get_value("Employee", {'employee_id': employee_id}, 'user_id')
	
	if not employee_user_id:
		return response("Bad Request", 404, None, "No account found for Employee ID {employee_id}. Please check and try again.".format(employee_id=employee_id))

	return response("success", 200, {"employee_user_id": employee_user_id})

def get_otp(employee_user_id: str=None, otp_source: str=None):
	"""
	sends OTP to the employee 

	params
	emaployee_user_id
	otp_source - where you want the OTP to be sent to sms, whatsapp, mail


	returns
	success message
	temp_id - which would be used to verify the authenticity of the OTP
	
	"""
	otp_secret = get_otpsecret_for_(employee_user_id)
	token = int(pyotp.TOTP(otp_secret).now())
	tmp_id = frappe.generate_hash(length=8)
	cache_2fa_data(employee_user_id, token, otp_secret, tmp_id)

	if otp_source.lower() == "sms":
		verification_obj = process_2fa_for_sms(employee_user_id, token, otp_secret)
		if not verification_obj["token_delivery"]:
			return response(_("SMS Not Sent"), 503, None,
				_("We could not send the code by SMS. Please choose Email or WhatsApp, or contact the IT Helpdesk."),
				"SMS_NOT_SENT")
			
	elif otp_source.lower() == "email":
		verification_obj = process_2fa_for_email(employee_user_id, token, otp_secret)
		
	elif otp_source.lower() == "whatsapp":
		verification_obj = process_2fa_for_whatsapp(employee_user_id, token, otp_secret)

	result = {
		"message": "Password reset instructions sent via {otp_source}".format(otp_source=otp_source),
		"temp_id": tmp_id,
	}

	return response("Success", 201, result)


def set_password(employee_user_id, new_password):
	"""
	used to set the new password

	params
	new_password
	employee_user_id

	returns
	success message
	
	"""
	try:
		_update_password(employee_user_id, new_password)
		frappe.db.set_value("Employee", {'employee_id':employee_user_id}, "registered", 1)
		message =  {
				'message': _('Password Updated!')
			}
		return response("Success", 200, message)
	except Exception as e:
		return response("Error", 500, {}, str(e))

@frappe.whitelist(allow_guest=True)
def user_login(employee_id: str, password: str):
	try:
		if not employee_id:
			return response(_("Missing Employee ID"), 400, None,
				_("Please enter your Employee ID."))

		if not password:
			return response(_("Missing Password"), 400, None,
				_("Please enter your password."))

		username =  frappe.db.get_value("Employee", {'employee_id': employee_id}, 'user_id')
		if not username:
			return response(_("Account Not Found"), 400, None,
				_("No account found for Employee ID {0}. Please check and try again.").format(employee_id))

		auth = frappe.auth.LoginManager()
		auth.authenticate(user=username, pwd=password)
		auth.post_login()
		msg={'status':200, 'text':frappe.local.response.message, 'user': frappe.session.user}
		# Fetch OAuth2 Token (replacing the old API Key "OAuth1" method)
		client_id = frappe.db.get_value("OAuth Client", {"app_name": "OneFM"}, "client_id")
		if not client_id:
			frappe.log_error(
				title=f"Mobile API: authentication.user_login | {employee_id}",
				message="OAuth Client 'OneFM' is not configured. Mobile login cannot issue a token.",
			)
			frappe.db.commit()
			return response(_("Sign-In Unavailable"), 500, None,
				_("Sign-in is temporarily unavailable. Please contact the IT Helpdesk."))

		args = {
			'client_id': client_id,
			'grant_type': 'password',
			'username': username,
			'password': password
		}

		from frappe.integrations.oauth2 import get_oauth_server
		session, session_obj = frappe.local.session, frappe.local.session_obj
		_headers, body, token_status = get_oauth_server().create_token_response(
			"/api/method/frappe.integrations.oauth2.get_token", "POST", urlencode(args),
			{"Content-Type": "application/x-www-form-urlencoded"}, {}
		)
		# The password grant resumes the session from the request, which has no sid, so it becomes Guest.
		frappe.local.session, frappe.local.session_obj = session, session_obj

		if token_status == 200:
			token_data = json.loads(body)
			msg['token'] = f"Bearer {token_data.get('access_token')}"
			msg['refresh_token'] = token_data.get('refresh_token')
		else:
			frappe.log_error(
				title=f"Mobile API: authentication.user_login | {employee_id}",
				message=f"OAuth2 token request failed with status {token_status}\n\n{body}",
			)
			frappe.db.commit()
			return response(_("Sign-In Failed"), 401, None,
				_("We could not complete your sign-in. Please try again, or contact the IT Helpdesk."))
		user, user_roles, user_employee =  get_current_user_details()
		msg.update(user_employee)
		msg.update({"roles": user_roles})
		if "Operations Manager" in user_roles or "Projects Manager" in user_roles or "Site Supervisor" in user_roles:
			msg.update({"supervisor": 1})
		else:
			msg.update({"supervisor": 0})
		endpoint_state = frappe.db.get_single_value("ONEFM General Setting", 'enable_face_recognition_endpoint')
		msg['endpoint_state'] = endpoint_state
		msg['employee_endpoint_state'] = user_employee.custom_enable_face_recognition
		msg['shift_working'] = user_employee.shift_working
		return response("success", 200, msg)
	except frappe.exceptions.AuthenticationError:
		# Frappe checks the password FIRST and the enabled flag second (frappe/auth.py),
		# so "User disabled or missing" means the password was actually correct and only
		# the deactivated User is blocking the employee. Telling them "wrong password"
		# there sends them into an endless reset loop that can never succeed, so split
		# the two causes and give the app a stable code to branch on.
		reason = cstr(frappe.local.response.get("message") or "")
		if "disabled" in reason.lower():
			return response(_("Account Disabled"), 401, None,
				_("Your account has been deactivated. Please contact the IT Helpdesk."),
				error_code="ACCOUNT_DISABLED")

		return response(_("Sign-In Failed"), 401, None,
			_("Incorrect Employee ID or password. Please try again."),
			error_code="INVALID_CREDENTIALS")
	except Exception as e:
		frappe.log_error(
			title=f"Mobile API: authentication.user_login | {employee_id}",
			message=frappe.get_traceback(),
		)
		frappe.db.commit()
		return response(_("Something Went Wrong"), 500, None,
			strip_html(cstr(e)) or type(e).__name__)


@frappe.whitelist(allow_guest=True)
def refresh_token(refresh_token: str = None):
	"""
	Exchange a valid OAuth2 refresh token for a new access token so the mobile app can
	keep the user signed in without re-entering credentials.

	params
	refresh_token (str): the refresh_token issued by user_login

	returns
	token (str): new "Bearer <access_token>"
	refresh_token (str): the rotated refresh_token to store for next time
	"""
	try:
		if not refresh_token:
			return response("Bad Request", 400, None, "refresh_token is required.")

		if not frappe.db.exists("OAuth Bearer Token", {"refresh_token": refresh_token, "status": "Active"}):
			return response("error", 401, None, _("Refresh token is invalid or expired. Please log in again."))

		client_id = frappe.db.get_value("OAuth Client", {"app_name": "OneFM"}, "client_id")
		if not client_id:
			return response("error", 500, None, "OAuth Client 'OneFM' not configured in the system.")

		args = {
			'client_id': client_id,
			'grant_type': 'refresh_token',
			'refresh_token': refresh_token,
		}
		from frappe.integrations.oauth2 import get_oauth_server
		_headers, body, token_status = get_oauth_server().create_token_response(
			"/api/method/frappe.integrations.oauth2.get_token", "POST", urlencode(args),
			{"Content-Type": "application/x-www-form-urlencoded"}, {}
		)

		if token_status == 200:
			token_data = json.loads(body)
			msg = {
				'token': f"Bearer {token_data.get('access_token')}",
				# oauthlib rotates the refresh token; keep the new one if returned,
				# otherwise the caller reuses the existing one.
				'refresh_token': token_data.get('refresh_token') or refresh_token,
			}
			return response("success", 200, msg)

		# Refresh token expired/revoked — client must log in again.
		return response("error", 401, None, "Refresh token is invalid or expired. Please log in again.")
	except Exception as e:
		print(frappe.get_traceback(), 'Refresh Token')
		return response("error", 500, None, str(e))


@frappe.whitelist(allow_guest=True)
def enrollment_status(employee_id: str):
	"""
	Check if employee is enrolled 

	params
	employee_id

	returns
	success message
	enrolled - True/False
	
	"""
	try:
		if not employee_id:
			return response(_("Missing Employee ID"), 400, None,
				_("Please enter your Employee ID."))

		employee = frappe.db.get_value(
			'Employee',
			{'employee_id':employee_id}
			,['status', 'enrolled', 'registered', 'employee_name', 'user_id','employee_name_in_arabic'], as_dict=1)
		if employee:
			if (employee.status in ['Left', 'Court Case']):
				return response(_("Account Not Active"), 403, None,
					_("Your employee record is marked as '{0}' and cannot sign in. "
					  "Please contact the HR Department.").format(employee.status))
			elif (not employee.user_id):
				return response(_("No Login Account"), 404, None,
					_("No login account is set up for Employee ID {0}. "
					  "Please contact the IT Helpdesk.").format(employee_id))
			else:
				return response("success", 200, {
					"enrolled": employee.enrolled,
					"registered": employee.registered,
					"employee_name":employee.employee_name,
					"employee_name_ar":employee.employee_name_in_arabic},
				)
		else:
			return response(_("Employee Not Found"), 404, None,
				_("No employee record found for Employee ID {0}. Please check and try again.").format(employee_id))
	except Exception as e:
		frappe.log_error(
			title=f"Mobile API: authentication.enrollment_status | {employee_id}",
			message=frappe.get_traceback(),
		)
		frappe.db.commit()
		return response(_("Something Went Wrong"), 500, None,
			strip_html(cstr(e)) or type(e).__name__)