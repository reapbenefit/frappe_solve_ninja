import frappe
import json
from samaaja.api.common import custom_response
from frappe.query_builder.functions import Count, Sum
from solve_ninja.api.common import validate_and_normalize_mobile
from frappe.sessions import delete_session
from frappe.query_builder import Order
from frappe.handler import logout as frappe_logout
logger = frappe.logger("api", allow_site=True, file_count=50)
logger.setLevel("DEBUG")
from solve_ninja.utils import find_user_by_mobile
import requests
from solve_ninja.utils import parse_request_data
from solve_ninja.services.glific_manager import GlificManager
from solve_ninja.services.user.user_manager import queue_profile_summary
from solve_ninja.api.single_message_action import _setting
from solve_ninja.access import (
	is_contact_username,
	limit_visitors,
	page_bounds,
	public_name,
	require_act_for,
	require_own_mobile,
	save_review,
)

@frappe.whitelist()
def update_user_summary(mobile=None, username=None):
	if mobile and username:
		frappe.throw("Provide either mobile number or username, not both")
	if not mobile and not username:
		frappe.throw("Mobile number or username is mandatory")

	if not username:
		_, _, username = find_user_by_mobile(mobile)
		if not username:
			frappe.throw(f"User not found with mobile number {mobile}")
	elif username:
		if not frappe.db.exists("User", {"username": username}):
			frappe.throw(f"User not found with username {username}")
			
	#call an API endpoint to update the user summary
	user = frappe.db.get_value("User", {"username": username})
	require_act_for(user)

	try:
		if _setting("use_frappe_profiles"):
			# Runs in the background. False means one is already on its way.
			queue_profile_summary(user)
			return custom_response("User summary update started", None, 200, False)
		response = requests.post(
		f"{frappe.conf.get('cmp_backend_base_url')}/ai/profile_summary/{username}",
			headers={"Content-Type": "application/json"}
		)
		if response.status_code != 200:
			frappe.log_error(response.text, "Update User Summary Error")
			return custom_response("Failed to update user summary", None, 500, True)
		return custom_response("User summary updated successfully", None, 200, False)
	except Exception as e:
		frappe.log_error(frappe.get_traceback(), "Update User Summary Error")
		return custom_response("Failed to update user summary", None, 500, True)

NEW_USER_FIELDS = (
	"email", "mobile_no", "phone", "username", "first_name", "middle_name", "last_name", "full_name",
	"gender", "birth_date", "age", "city", "state", "location", "language", "org_id", "bio",
	"headline", "interest", "source_of_acquisition", "send_welcome_email",
)


@frappe.whitelist()
def new():
	frappe.only_for("System Manager")
	user_data = json.loads(frappe.request.data)
	try:
		mobile_no = user_data.get("mobile_no")
		email = user_data.get("email")
		if not mobile_no:
			frappe.throw("mobile_no field is mandatory")

		if not email:
			frappe.throw("email field is mandatory")

		existing = frappe.db.exists(
			"User", {
				"mobile_no": mobile_no
			}
		)

		if existing:
			frappe.throw("User already exists with mobile no")

		existing = frappe.db.exists(
			"User", {
				"name": email
			}
		)

		if existing:
			frappe.throw("User already exists with email")

		user = frappe.get_doc(
			{
				"doctype": "User",
				# Never accept roles, user_type or any other field that grants access.
				**{field: user_data[field] for field in NEW_USER_FIELDS if field in user_data},
			}
		)
		user.insert(ignore_permissions=True)
		user = user.as_dict()
		return user
	except Exception as e:
		frappe.db.rollback()
		return custom_response(str(e), None, 500, True)


@frappe.whitelist(allow_guest=True)
def submit_user_review(review):
	return save_review("User Review", review)

@frappe.whitelist(allow_guest=True)
def get_ninjas(verified=False, page_length=None, start=0):
	limit_visitors("member_lists", limit=3000)
	page_length, start = page_bounds(page_length, start)
	Events = frappe.qb.DocType("Events")
	User = frappe.qb.DocType("User")

	query = (
		frappe.qb.from_(User)
		.select(
			User.full_name.as_("full_name"),
			User.name.as_("name"),
			User.city.as_("city"),
			User.user_image.as_("user_image"),
			User.verified_by.as_("verified_by"),
			User.username.as_("username"),
			User.headline.as_("focus_area"),
		)
		.where(
			User.name.notin(["solveninja@reapbenefit.org", "gautamp@reapbenefit.org"])
		)
		.orderby(
			User.creation, order=frappe.qb.asc
		)
		.orderby(User.name)  # many share a creation time; without this, pages repeat or skip people
	)
	if verified:
		query = query.where((User.verified_by.isnotnull()) & (User.verified_by != ''))
	
	query = query.limit(page_length).offset(start)
	# Run the query with debug enabled
	# Some old usernames are an email address or phone number: leave those members out.
	result = [row for row in query.run(as_dict=True) if not is_contact_username(row.username)]

	for row in result:
		row.pop("name", None)  # contains the phone number
		row.full_name = public_name(row.full_name)
		row.verified_by = bool(row.verified_by)  # pages only need to know whether, not by whom
		if frappe.conf.get("cmp_base_url"):
			row.user_profile = f"{frappe.conf.get('cmp_base_url')}/user-profile/{row.username}"
		else:
			row.user_profile = frappe.utils.get_url(f"/user-profile/{row.username}")
	return result

def get_user_badges(user, badge_type=None):
	badges = frappe.get_all("Badge", filters=[["_user_tags", "like", f"%{badge_type}%"]], pluck="name")
	UserBadge = frappe.qb.DocType("User badge")
	Badge = frappe.qb.DocType("Badge")

	query = (
		frappe.qb.from_(Badge)
		.join(UserBadge)
		.on(UserBadge.badge == Badge.name)
		.select(
			Badge.title.as_("title")
		)
		.where(
			UserBadge.user == user
		)
		.where(
			Badge.name.isin(badges)
		)

	)
	
	result = query.run(as_dict=True)
	result = [d['title'] for d in result]

	return result

def user_interested_in(user):
	user_event_details_category = frappe.db.sql("""SELECT 
			e.category AS category, 
			COUNT(*) 
		FROM 
			`tabEvents` e 
		WHERE 
			e.user = %s 
			AND e.category IS NOT NULL 
		GROUP BY 
			e.category 
		ORDER BY 
			COUNT(*) DESC 
		LIMIT 3""", user,as_dict=True)

	return [d['category'] for d in user_event_details_category]


@frappe.whitelist(allow_guest=True)  # WhatsApp sends the secret instead of logging in
def get_contributions():
	"""
	Public endpoint to fetch the number of events associated with a user based on their mobile number.
	Supports GET request with ?mobile=<number>&from_date=<YYYY-MM-DD>&to_date=<YYYY-MM-DD>
	"""
	require_own_mobile()
	message = 'success'
	data = {}
	status_code = 200
	error = False

	try:
		mobile_no = frappe.form_dict.get("mobile")
		from_date = frappe.form_dict.get("from_date")
		to_date = frappe.form_dict.get("to_date")

		if not mobile_no:
			frappe.throw("Mobile number is mandatory.")

		mobile_no = validate_and_normalize_mobile(mobile_no)
		user = f"{mobile_no}@solveninja.org"

		clauses = ["e.user = %s"]
		params = [user]

		if from_date and to_date:
			clauses.append("e.date_of_action BETWEEN %s AND %s")
			params.extend(
				[
					frappe.utils.get_datetime(f"{from_date} 00:00:00"),
					frappe.utils.get_datetime(f"{to_date} 23:59:59"),
				]
			)
		elif from_date:
			clauses.append("e.date_of_action >= %s")
			params.append(frappe.utils.get_datetime(f"{from_date} 00:00:00"))
		elif to_date:
			clauses.append("e.date_of_action <= %s")
			params.append(frappe.utils.get_datetime(f"{to_date} 23:59:59"))

		events = frappe.db.sql(
			f"SELECT e.* FROM `tabEvents` e WHERE {' AND '.join(clauses)}",
			tuple(params),
			as_dict=True,
		)
		data = {"action_count": len(events), "actions": events}

	except Exception as e:
		frappe.log_error(title="get_contributions failed", message=frappe.get_traceback())
		message = str(e)
		status_code = 500
		error = True

	return custom_response(message, data, status_code, error)

@frappe.whitelist(allow_guest=True)  # WhatsApp sends the secret instead of logging in
def get_ninja_profile():
	"""
	Public API to get ninja profile details based on mobile number.
	Expects JSON with mobile field or GET parameter ?mobile=<number>
	Returns only Ninja Profile doctype data.
	"""
	require_own_mobile()
	message = "Ninja profile fetched successfully"
	status_code = 200
	error = False
	data = {}

	try:
		# Handle both POST (JSON) and GET requests
		mobile_no = None
		if frappe.request.method == "POST" and frappe.request.data:
			request_data = json.loads(frappe.request.data)
			mobile_no = request_data.get("mobile")
		else:
			mobile_no = frappe.form_dict.get("mobile")

		if not mobile_no:
			raise ValueError("Mobile number is mandatory")

		# Validate and normalize mobile number
		mobile_no = validate_and_normalize_mobile(mobile_no)
		user_email = f"{mobile_no}@solveninja.org"

		# Check if user exists
		if not frappe.db.exists("User", {"mobile_no": mobile_no}):
			raise ValueError(f"User not found with mobile number {mobile_no}")

		# Get Ninja Profile data
		if frappe.db.exists("Ninja Profile", user_email):
			ninja_profile = frappe.get_doc("Ninja Profile", user_email)
			data = ninja_profile.as_dict()
			# Remove system fields that are not needed
			for field in ['docstatus', 'idx', 'owner', 'modified_by', 'doctype', 'creation', 'modified']:
				data.pop(field, None)
		else:
			raise ValueError("Ninja Profile not found for this user")

		return custom_response(message, data, status_code, error)

	except Exception as e:
		frappe.log_error(frappe.get_traceback(), "Get Ninja Profile Error")

		message = str(e)
		status_code = 500
		error = True
		data = {}

	return custom_response(message, data, status_code, error)

@frappe.whitelist(allow_guest=True)  # WhatsApp sends the secret instead of logging in
def get_ninja_stats(mobile=None):
	"""
	A member's numbers as a ready WhatsApp message.

	Migrated from the Server Script get_ninja_stats. The old address /api/method/get_ninja_stats
	still works (see override_whitelisted_methods) and the reply has the same shape.
	"""
	require_own_mobile()
	empty = {
		"success": False,
		"ninja_name": "",
		"contributions": 0,
		"hours_invested": 0.0,
		"rank": 0,
		"last_active_date_bot": "N/A",
		"last_action_date": "N/A",
	}
	mobile = str(mobile or "").strip()
	if not mobile:
		return {**empty, "reply_text": "Oops! We couldn't read your phone number. Please try again."}

	user = find_user_by_mobile(mobile)[0]
	ninja = user and frappe.db.get_value(
		"Ninja Profile",
		user,
		["ninja_name", "contributions", "hours_invested", "rank", "last_active_date_bot", "last_action_date"],
		as_dict=True,
	)
	if not ninja:
		return {
			**empty,
			"reply_text": "Oops! We couldn't find a Ninja Profile linked to this phone number. Let's get you registered!",
		}

	stats = {
		"ninja_name": ninja.ninja_name or "Ninja",
		"contributions": ninja.contributions or 0,
		"hours_invested": ninja.hours_invested or 0.0,
		"rank": ninja.rank or 0,
		"last_active_date_bot": str(ninja.last_active_date_bot or "No activity yet"),
		"last_action_date": str(ninja.last_action_date or "No action yet"),
	}
	reply_text = (
		f"Hello {stats['ninja_name']}! 🥷 Here are your stats:\n\n"
		f"🏆 Rank: {stats['rank']}\n"
		f"🎯 Contributions: {stats['contributions']}\n"
		f"⏱️ Hours Invested: {stats['hours_invested']}\n"
		f"📅 Last Action: {stats['last_action_date']}"
	)
	return {"success": True, "reply_text": reply_text, **stats}


@frappe.whitelist(allow_guest=True)
def logout(username=None):
	"""
	Logout all sessions for a given username using Frappe's LoginManager.
	If username is not provided, uses the current user.
	"""
	if username and username != frappe.session.user:
		# Only an administrator may end somebody else's sessions.
		frappe.only_for("System Manager")

	message = "Logout successful"
	status_code = 200
	error = False
	data = {}

	try:

		if username:
			logger.info(f"LOGOUT - Username provided: {username}")
			if not frappe.db.exists("User", username):
				logger.info(f"LOGOUT - User {username} not found.")
				raise ValueError(f"User {username} not found")
		else:
			logger.info("LOGOUT - No username provided, using current session user.")
			username = frappe.session.user
			logger.info(f"LOGOUT - Current user is: {username}")
		
		frappe_logout()

		# Use Frappe's built-in clear_sessions function
		# This is the proper way to logout all sessions for a user
		clear_sessions(user=username, force=True)

		data = {"message": f"All sessions logged out for user: {username}"}

	except Exception as e:
		frappe.log_error(frappe.get_traceback(), "Logout All Sessions Error")
		message = str(e)
		status_code = 500
		error = True
		data = {}

	frappe.db.commit()
	return custom_response(message, data, status_code, error)

def update_user_creation_field(mobile_no, creation_date_time):
	try:
	  
		# Validate and normalize mobile number
		mobile_no = validate_and_normalize_mobile(mobile_no)
		user_email = f"{mobile_no}@solveninja.org"

		# Check if user exists
		if not frappe.db.exists("User", {"mobile_no": mobile_no}):
			raise ValueError(f"User not found with mobile number {mobile_no}")
		
		# Validate and format datetime
		try:
			# Parse to datetime object for validation
			parsed_datetime = frappe.utils.get_datetime(creation_date_time)
			# Convert back to properly formatted string
			formatted_creation = frappe.utils.get_datetime_str(parsed_datetime)
		except (ValueError, TypeError):
			raise ValueError("Invalid datetime format. Expected format: YYYY-MM-DD HH:MM:SS")
		
		# Update creation field directly in database
		frappe.db.set_value(
			"User", 
			user_email, 
			"creation", 
			formatted_creation
		)

		return True

	except Exception as e:
		frappe.log_error(frappe.get_traceback(), "Update User Creation Field Error")
		raise e

def clear_sessions(user=None, keep_current=False, device=None, force=False):
	"""Clear other sessions of the current user. Called at login / logout

	:param user: user name (default: current user)
	:param keep_current: keep current session (default: false)
	:param device: delete sessions of this device (default: desktop, mobile)
	:param force: triggered by the user (default false)
	"""

	reason = "Logged In From Another Session"
	if force:
		reason = "Force Logged out by the user"

	for sid in get_sessions_to_clear(user, keep_current, device):
		delete_session(sid, reason=reason)


def get_sessions_to_clear(user=None, keep_current=False, device=None):
	"""Returns sessions of the current user. Called at login / logout

	:param user: user name (default: current user)
	:param keep_current: keep current session (default: false)
	:param device: delete sessions of this device (default: desktop, mobile)
	"""
	if not user:
		user = frappe.session.user

	if not device:
		device = ("desktop", "mobile")

	if not isinstance(device, tuple | list):
		device = (device,)

	offset = 0

	session = frappe.qb.DocType("Sessions")
	session_id = frappe.qb.from_(session).where((session.user == user) & (session.device.isin(device)))
	if keep_current:
		offset = max(0, offset - 1)
		session_id = session_id.where(session.sid != frappe.session.sid)

	query = (
		session_id.select(session.sid).offset(offset).limit(100).orderby(session.lastupdate, order=Order.desc)
	)

	return query.run(pluck=True)


@frappe.whitelist()
def add_contact_to_glific():
	limit_visitors("add_contact_to_glific", limit=500)
	try:
		request_data = parse_request_data()
		return GlificManager.create_contact(request_data).to_custom_response()
		
	except Exception as e:
		frappe.log_error(f"Error in add_contact_to_glific: {str(e)}")
		return custom_response(
			message="Failed to add contact to Glific",
			data={"error": str(e)},
			status_code=500,
			error=True,
		)
    