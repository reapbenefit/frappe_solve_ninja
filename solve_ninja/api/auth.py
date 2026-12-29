import frappe
import hmac
import secrets
from frappe.rate_limiter import rate_limit
from frappe.utils import now_datetime, add_to_date
from samaaja.api.common import custom_response
from solve_ninja.access import caller_address, is_trusted_link, limit_calls
from solve_ninja.utils import (
	find_user_by_mobile,
	is_administrator_account,
	parse_request_data,
	safe_get,
	validate_and_normalize_mobile,
)


class WhatsappOptedOutError(Exception):
	"""The person told us to stop WhatsApp messages, so we must not opt them in again."""


@frappe.whitelist()
@rate_limit(limit=5, seconds=60 * 60)
def generate_login_url():
	"""
	Generate a one-click login URL for a user identified by mobile number.
	Caller must be a System Manager. Expects JSON/form with "mobile" field.
	Returns a URL with sid that logs in the target user when opened.
	"""
	frappe.only_for("System Manager")

	message = "Login URL generated successfully"
	data = ""
	status_code = 200
	error = False

	try:
		request_data = parse_request_data()
		mobile = request_data.get("mobile") or ""
		mobile = "".join(filter(str.isdigit, str(mobile)))
		if not mobile or len(mobile) not in [10, 12]:
			return custom_response("Please enter a valid 10 or 12-digit mobile number", "", 400, True)

		user_name, actual_mobile, username = find_user_by_mobile(mobile)
		if not user_name:
			return custom_response("No user found with this mobile number", "", 404, True)

		enabled = frappe.get_cached_value("User", user_name, "enabled")
		if not enabled:
			return custom_response("User account is disabled", "", 403, True)

		if is_administrator_account(user_name):
			return custom_response("Not allowed for administrator accounts", "", 403, True)

		original_user = frappe.session.user
		frappe.local.login_manager.login_as(user_name)
		sid = frappe.session.sid
		url = frappe.utils.get_url(f"?sid={sid}")
		if frappe.utils.cint(request_data.get("chatpop")):
			url = f"{url}&chatpop=true"
		frappe.local.login_manager.login_as(original_user)

		data = {"url": url, "user": user_name}
		return custom_response(message, data, status_code, error)
	except ValueError as e:
		return custom_response(str(e), "", 400, True)
	except Exception as e:
		frappe.log_error(f"Error generating login URL: {str(e)}", "Generate Login URL Error")
		return custom_response("Failed to generate login URL. Please try again.", "", 500, True)


@frappe.whitelist(allow_guest=True)
def send_otp(mobile):
	"""
	Send OTP to mobile number for login
	"""
	try:
		# Clean mobile number (remove any non-digit characters)
		mobile = ''.join(filter(str.isdigit, mobile))
		
		# Validate mobile number length (10 or 12 digits)
		if len(mobile) not in [10, 12]:
			return {
				"success": False,
				"message": "Please enter a valid 10 or 12-digit mobile number"
			}
		
		# Check if user exists with this mobile number
		user = frappe.db.get_value("User", {"mobile_no": mobile}, ["name", "enabled"], as_dict=True)
		
		# If 10-digit number and no user found, try with 91 prefix
		if not user and len(mobile) == 10:
			mobile_with_prefix = "91" + mobile
			user = frappe.db.get_value("User", {"mobile_no": mobile_with_prefix}, ["name", "enabled"], as_dict=True)
			if user:
				mobile = mobile_with_prefix  # Use the 12-digit version for consistency
		
		# If 12-digit number and no user found, try without country code (last 10 digits)
		if not user and len(mobile) == 12:
			mobile_without_prefix = mobile[-10:]  # Get last 10 digits
			user = frappe.db.get_value("User", {"mobile_no": mobile_without_prefix}, ["name", "enabled"], as_dict=True)
			if user:
				mobile = mobile_without_prefix  # Use the 10-digit version for consistency
		
		if not user:
			return {
				"success": False,
				"message": "No account found with this mobile number. Please sign up first."
			}
		
		if not user.enabled:
			return {
				"success": False,
				"message": "Your account is disabled. Please contact administrator."
			}
		
		# High enough for an event where everyone shares one Wi-Fi
		limit_calls("send_otp_from", caller_address(), limit=200, seconds=60 * 60)
		limit_calls("send_otp_to", mobile[-10:], limit=5, seconds=15 * 60)

		# Generate 6-digit OTP
		otp = str(100000 + secrets.randbelow(900000))
		
		# Invalidate any existing pending OTPs for this mobile number
		existing_otps = frappe.get_all("Login OTP", 
			filters={"mobile": mobile, "status": "Pending"},
			fields=["name"]
		)
		for existing_otp in existing_otps:
			frappe.db.set_value("Login OTP", existing_otp.name, "status", "Expired")
		
		# Store OTP in DocType with expiry (5 minutes)
		valid_till = add_to_date(now_datetime(), minutes=5)
		login_otp = frappe.get_doc({
			"doctype": "Login OTP",
			"mobile": mobile,
			"user": user.name,
			"otp": otp,
			"valid_till": valid_till,
			"status": "Pending"
		})
		login_otp.insert(ignore_permissions=True)
		frappe.db.commit()
		
		# Send OTP via WhatsApp using Glific HSM template
		whatsapp_sent = send_hsm_otp(mobile, otp)
		
		if whatsapp_sent:
			return {
				"success": True,
				"message": "OTP sent successfully to your WhatsApp"
			}
		else:
			return {
				"success": False,
				"message": "Your OTP was not sent to your WhatsApp. Please try again."
			}
		
	except frappe.TooManyRequestsError:
		frappe.clear_messages()
		return {
			"success": False,
			"message": "Too many codes requested. Please try again in 15 minutes."
		}
	except WhatsappOptedOutError:
		return {
			"success": False,
			"message": "You have turned off WhatsApp messages from Solve Ninja. Please message Solve Ninja on WhatsApp to turn them on, then try again."
		}
	except Exception as e:
		frappe.log_error(f"Error sending OTP", e)
		return {
			"success": False,
			"message": "Failed to send OTP. Please try again."
		}


@frappe.whitelist(allow_guest=True)
def verify_otp_login(mobile, otp, redirect_to=None):
	"""
	Verify OTP and login user
	"""
	try:
		# Clean mobile number
		mobile = ''.join(filter(str.isdigit, mobile))
		
		# Validate mobile number length (10 or 12 digits)
		if len(mobile) not in [10, 12]:
			return {
				"success": False,
				"message": "Invalid mobile number"
			}
		
		if not otp or len(otp) != 6:
			return {
				"success": False,
				"message": "Please enter a valid 6-digit OTP"
			}
		
		# Find the correct mobile number format that was used to store OTP
		# Check if user exists with this mobile number
		user = frappe.db.get_value("User", {"mobile_no": mobile}, ["name", "enabled"], as_dict=True)
		
		# If 10-digit number and no user found, try with 91 prefix
		if not user and len(mobile) == 10:
			mobile_with_prefix = "91" + mobile
			user = frappe.db.get_value("User", {"mobile_no": mobile_with_prefix}, ["name", "enabled"], as_dict=True)
			if user:
				mobile = mobile_with_prefix  # Use the 12-digit version for consistency
		
		# If 12-digit number and no user found, try without country code (last 10 digits)
		if not user and len(mobile) == 12:
			mobile_without_prefix = mobile[-10:]  # Get last 10 digits
			user = frappe.db.get_value("User", {"mobile_no": mobile_without_prefix}, ["name", "enabled"], as_dict=True)
			if user:
				mobile = mobile_without_prefix  # Use the 10-digit version for consistency
		
		if not user:
			return {
				"success": False,
				"message": "No account found with this mobile number"
			}
		
		# Get OTP from DocType using the normalized mobile number
		login_otp = frappe.get_all("Login OTP",
			filters={
				"mobile": mobile,
				"status": "Pending",
				"user": user.name
			},
			fields=["name", "valid_till"],
			order_by="creation desc",
			limit=1
		)
		
		if not login_otp:
			return {
				"success": False,
				"message": "OTP not found. Please request a new one."
			}
		
		login_otp = login_otp[0]
		otp_doc = frappe.get_doc("Login OTP", login_otp.name)
		
		# Check if OTP has expired
		if now_datetime() > otp_doc.valid_till:
			frappe.db.set_value("Login OTP", login_otp.name, "status", "Expired")
			frappe.db.commit()
			return {
				"success": False,
				"message": "OTP has expired. Please request a new one."
			}
		
		# Five tries per code, then a new one is needed
		limit_calls("verify_otp", login_otp.name, limit=5, seconds=10 * 60)

		# Verify OTP (get decrypted password from password field)
		decrypted_otp = otp_doc.get_password("otp")
		if not hmac.compare_digest(str(decrypted_otp).encode(), str(otp).encode()):
			return {
				"success": False,
				"message": "Invalid OTP. Please try again."
			}
		
		# Get user details
		user_name = otp_doc.user
		user = frappe.get_doc("User", user_name)
		
		if not user.enabled:
			return {
				"success": False,
				"message": "Your account is disabled. Please contact administrator."
			}
		
		# Mark OTP as Used
		frappe.db.set_value("Login OTP", login_otp.name, "status", "Used")
		frappe.db.commit()
		
		# Login the user
		frappe.local.login_manager.user = user_name
		frappe.local.login_manager.post_login()
		
		# Determine redirect URL
		default_redirect = "/desk"
		if user.user_type == "Website User":
			default_redirect = "/user-profile/me"
		
		# Check for redirect-to parameter
		if redirect_to:
			import urllib.parse
			# Decode the redirect URL
			decoded_redirect = urllib.parse.unquote(redirect_to)
			# Validate that it's a safe redirect (same domain or allowed external domains)
			if is_trusted_link(decoded_redirect):
				redirect_to = decoded_redirect
			else:
				redirect_to = default_redirect
		else:
			redirect_to = default_redirect
		
		return {
			"success": True,
			"message": "Login successful",
			"redirect_to": redirect_to,
			"user": user_name
		}
		
	except frappe.TooManyRequestsError:
		frappe.clear_messages()
		return {
			"success": False,
			"message": "Too many wrong codes. Please request a new one."
		}
	except Exception as e:
		frappe.log_error(f"Error verifying OTP", e)
		return {
			"success": False,
			"message": "Login failed. Please try again."
		}


def _is_not_opted_in(response):
	"""True when Glific refused a message because the contact has not opted in. It words this in two ways."""
	errors = (safe_get(response, "errors") or []) + (safe_get(response, "data", "sendHsmMessage", "errors") or [])
	messages = [str(error.get("message")).lower() for error in errors]
	return any("not opted in" in message or "invalid bsp status" in message for message in messages)


def _opt_in_existing_contact(glific_settings, mobile, name):
	"""
	Opt in a contact that Glific already has, for example from an import.
	Returns the contact id, or None if it did not work. Never overrides a person's own opt-out.
	"""
	phone = validate_and_normalize_mobile(mobile)
	contact = safe_get(glific_settings.get_contact_by_phone(phone), "data", "contactByPhone", "contact")
	if not contact:
		return None
	if contact.get("optoutTime"):
		raise WhatsappOptedOutError

	response = glific_settings.optin_contact(phone, contact.get("name") or name)
	if safe_get(response, "data", "optinContact", "errors"):
		return None
	return safe_get(response, "data", "optinContact", "contact", "id")


def send_hsm_otp(mobile, otp):
	"""
	Send OTP via WhatsApp using Glific HSM template
	"""
	# Get Solve Ninja Settings
	solve_ninja_settings = frappe.get_single("Solve Ninja Settings")

	# Check if Glific is enabled and login OTP template ID is configured
	if solve_ninja_settings.channel != "Glific" or not solve_ninja_settings.login_otp_template_id:
		frappe.log_error("Glific not enabled or login OTP template ID not configured")
		return False

	# Get user by mobile number
	user = frappe.db.get_value("User", {"mobile_no": mobile}, ["name"], as_dict=True)
	if not user:
		frappe.throw(f"User not found for mobile {mobile}")
		return False
	
	# Get Glific Settings
	glific_settings = frappe.get_doc("Glific Settings")

	# Get ninja profile to check for existing wa_id
	ninja_profile = frappe.get_doc("Ninja Profile", user.name, for_update=False)
	
	# Get contact ID - same pattern as badge notification
	contact_id = None

	if not ninja_profile.wa_id:
		# Get contact by phone if wa_id not stored
		mobile_no = validate_and_normalize_mobile(mobile)
		response = glific_settings.get_contact_by_phone(mobile_no)
		contact_id = (
			response
			.get('data', {})
			.get('contactByPhone', {})
			.get('contact', {})
			.get('id')
		)
		if contact_id:
			# Store wa_id in ninja profile for future use
			ninja_profile.db_set("wa_id", contact_id, commit=True)
			ninja_profile.reload()
	else:
		# Use existing wa_id
		contact_id = ninja_profile.wa_id

	# Self-heal: create + opt-in Glific contact if missing (e.g. legacy signup).
	if not contact_id:
		from solve_ninja.services.glific_manager import GlificManager

		user_name = (
			frappe.db.get_value("User", user.name, "full_name")
			or frappe.db.get_value("User", user.name, "first_name")
			or "Solve Ninja"
		)
		ensure_result = GlificManager.ensure_contact_for_user(
			mobile_no=mobile,
			name=user_name,
			user=user.name,
		)
		contact_id = ensure_result.data
		if contact_id:
			ninja_profile.reload()

	if not contact_id:
		frappe.log_error(f"Failed to get Glific contact for {mobile}")
		return False
	
	parameters = [f"{otp}"]

	# Send HSM message using the existing method
	response = glific_settings.send_hsm_message(contact_id, solve_ninja_settings.login_otp_template_id, parameters)

	# Already in Glific but never opted in: opt in and send once more
	if _is_not_opted_in(response):
		full_name = frappe.db.get_value("User", user.name, "full_name") or "Solve Ninja"
		opted_in_id = _opt_in_existing_contact(glific_settings, mobile, full_name)
		if opted_in_id:
			response = glific_settings.send_hsm_message(
				opted_in_id, solve_ninja_settings.login_otp_template_id, parameters
			)

	# Check if message was sent successfully
	if response and response.get("data") and response["data"].get("sendHsmMessage"):
		message_data = response["data"]["sendHsmMessage"]
		if message_data.get("message") and not message_data.get("errors"):
			return True
		else:
			frappe.log_error(f"HSM send failed", message_data.get('errors'))
			return False
	else:
		# Handle specific error cases
		if response and response.get("errors"):
			error_messages = [error.get("message", "Unknown error") for error in response["errors"]]
			error_text = "; ".join(error_messages)
			frappe.log_error(f"HSM send failed for {mobile}: {error_text}")
			
			# Check for specific BSP status error and try fallback
			if "invalid BSP status" in error_text.lower():
				frappe.log_error(f"Contact {mobile} has invalid BSP status - trying fallback regular message")
				
				# Try sending a regular message as fallback
				try:
					fallback_message = f"Your OTP for Solve Ninja login is: {otp}. This OTP is valid for 5 minutes."
					fallback_response = glific_settings.send_whatsapp_message(contact_id, fallback_message)
					
					if fallback_response and fallback_response.get("data") and fallback_response["data"].get("sendMessage"):
						fallback_data = fallback_response["data"]["sendMessage"]
						if fallback_data.get("message") and not fallback_data.get("errors"):
							frappe.log_error(f"Fallback OTP sent successfully to {mobile}")
							return True
						else:
							frappe.log_error(f"Fallback message failed", fallback_data.get('errors'))
					else:
						frappe.log_error(f"Fallback message failed", fallback_response)
				except Exception as e:
					frappe.log_error(f"Fallback message error for {mobile}: {str(e)}")
			
			return False
		else:
			frappe.log_error(f"Invalid HSM response for {mobile}", response)
			return False
