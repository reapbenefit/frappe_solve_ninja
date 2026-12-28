# Copyright (c) 2025, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe.utils import pretty_date, cint
from frappe import _
from frappe.utils import logger
from solve_ninja.api.follow import session_follows
from solve_ninja.api.profile_edit import serialize_portfolio
from solve_ninja.models.user_portfolio import UserPortfolio
from solve_ninja.access import hide_contacts, hide_private, limit_visitors, may_act_for, public_name, require_act_for

logger.set_log_level("DEBUG")
logger = frappe.logger("api", allow_site=True, file_count=50)

# The only fields a visitor without a login receives.
PUBLIC_USER_FIELDS = ("first_name", "last_name", "full_name", "username", "bio")
PUBLIC_NINJA_FIELDS = ("ninja_level", "followers_count", "following_count", "project_views", "hours_invested", "contributions")
PUBLIC_ACTION_FIELDS = (
	"event_id", "title", "type", "category", "description", "date_of_action", "hours_invested", "attachment1",
	"attachment2", "is_pinned", "metadata_location", "location_name", "views", "view_count",
)  # fmt: skip
PUBLIC_ACTION_TEXTS = ("title", "description", "metadata_location", "location_name")
# Import accounts own hundreds of thousands of actions: loading them would block the site.
PUBLIC_ACTIONS_MAX = 2000


def get_public_profile(username):
	"""Profile for visitors who are not logged in: only what the page shows, never contact details."""
	from solve_ninja.api.events_metadata import get_project_views_for_user

	limit_visitors("get_user_profile", limit=3000)
	# User IDs contain phone numbers, so visitors may only look people up by username.
	if not username or username == "me" or "@" in str(username):
		frappe.throw(_("Login required"), frappe.PermissionError)
	user = load_user(str(username))
	disallow_special_users(user.name)
	if not user.enabled:
		raise frappe.DoesNotExistError(f"User '{username}' not found")

	ninja, metadata, partner = get_user_related_docs(user.name)
	portfolio = serialize_portfolio(metadata)
	views = get_project_views_for_user(user.name)
	current = {field: hide_contacts(user.get(field) or "") for field in PUBLIC_USER_FIELDS}
	for field in ("first_name", "full_name"):
		current[field] = public_name(user.get(field))
	for field in ("user_image", "banner_image"):
		current[field] = f"{frappe.utils.get_url()}{user.get(field)}" if user.get(field) else None
	current.update(
		tagline=hide_contacts(portfolio["tagline"]),
		city=portfolio["city"],
		state=portfolio["state"],
		is_verified=bool(frappe.db.exists("User Review", {"user": user.name, "status": "Accepted"})),
		is_following=False,
		is_logged_in=False,
		project_views=views,
		views=views,
		partner={"partner_name": partner.partner_name or "", "partner_logo": partner.partner_logo or ""} if partner else None,
	)
	actions = []
	if frappe.db.count("Events", {"user": user.name}) <= PUBLIC_ACTIONS_MAX:
		actions = _get_user_actions(user.name)[0]
	return hide_private(
		{
			"current_user": current,
			"ninja_profile": {field: ninja.get(field) for field in PUBLIC_NINJA_FIELDS} if ninja else None,
			"user_metadata": {"active_since": metadata.get("active_since")} if metadata else None,
			"project_views": views,
			"actions": [
				{field: hide_contacts(row.get(field)) if field in PUBLIC_ACTION_TEXTS else row.get(field) for field in PUBLIC_ACTION_FIELDS}
				for row in actions
			],
			**{
				key: [{field: hide_contacts(value) for field, value in row.items()} for row in portfolio[key]]
				for key in ("experience", "education", "interests")
			},
		}
	)


@frappe.whitelist(allow_guest=True)
def get_user_profile(username=None):
	if frappe.session.user == "Guest":
		return get_public_profile(username)
	user = load_user(username)
	disallow_special_users(user.name)

	user_detail = frappe._dict()
	user_detail.current_user = user
	user_detail.current_user.is_verified = True if frappe.db.exists("User Review", {"user": user.name, "status": "Accepted"}) else False
	user_detail.current_user.profile_url = f"{frappe.utils.get_url()}/user-profile/{user.username}"
	user_detail.current_user.user_image = f"{frappe.utils.get_url()}{user.user_image}" if user.user_image else None
	user_detail.current_user.banner_image = (
		f"{frappe.utils.get_url()}{user.banner_image}" if user.get("banner_image") else None
	)
	user_detail.current_user.bio = user.get("bio") or ""

	user_detail.ninja_profile, user_detail.user_metadata, partner = get_user_related_docs(user.name)
	user_detail.current_user.is_logged_in, user_detail.current_user.is_system_manager = get_user_flags(user)
	user_detail.current_user.is_following = session_follows(user.name)
	user_detail.actions, user_detail.current_user.highlighted_action = _get_user_actions(user.name)
	user_detail.skills, user_detail.current_user.partners = _get_user_badges(user.name)
	user_detail.reviews = get_user_reviews(user.name)
	user_detail.superheroes = get_user_superheroes(user.name)
	user_detail.skill_assignment_log = _get_skill_assignment_log(user.name)

	from solve_ninja.api.events_metadata import get_project_views_for_user

	user_detail.project_views = get_project_views_for_user(user.name)
	user_detail.current_user.project_views = user_detail.project_views
	user_detail.current_user.views = user_detail.project_views

	# Additive portfolio fields for profile self-edit (tagline is not User.headline).
	portfolio = serialize_portfolio(user_detail.user_metadata)
	user_detail.current_user.tagline = portfolio["tagline"]
	user_detail.current_user.city = portfolio["city"]
	user_detail.current_user.state = portfolio["state"]
	user_detail.experience = portfolio["experience"]
	user_detail.education = portfolio["education"]
	user_detail.interests = portfolio["interests"]

	if partner and user_detail.user_metadata:
		user_detail.current_user.partner = {
			"partner_name": partner.partner_name if partner.partner_name else "",
			"partner_logo": partner.partner_logo if partner.partner_logo else ""
		}
	else:
		user_detail.current_user.partner = None
	if not may_act_for(user.name):
		return hide_private(user_detail)
	return user_detail

# Never select "*": User also holds keys, IP addresses and login details.
EXTRA_USER_FIELDS = ["middle_name", "headline", "interest", "city", "state", "verified_by", "language", "creation"]


def load_user(username):
	user_fields = ["name", "first_name", "last_name", "full_name", "email", "username", "enabled", "user_image", "username", "birth_date", "gender", "banner_image", "mobile_no", "bio", "location"]
	if not username or username == "me":
		username = frappe.session.user

	if "@" in username:
		if not frappe.db.exists("User", username):
			raise frappe.DoesNotExistError(f"User '{username}' not found")
		return frappe.db.get_value("User", username, user_fields, as_dict=True)

	if not frappe.db.exists("User", {"username": username}):
		raise frappe.DoesNotExistError(f"User '{username}' not found")
	return frappe.get_value("User", {"username": username}, [*user_fields, *EXTRA_USER_FIELDS], as_dict=True)


def disallow_special_users(user_name):
	if user_name in ["Administrator", "Guest"]:
		raise frappe.PermissionError(_("User not found or not allowed"))


def get_user_flags(user):
	session_user = frappe.session.user
	is_logged_in = session_user == user.name
	is_system_manager = frappe.db.exists("Has Role", {"parent": session_user, "role": "System Manager"})
	return is_logged_in, bool(is_system_manager)


def get_user_related_docs(user_name):
	ninja_profile = frappe.get_doc("Ninja Profile", user_name) if frappe.db.exists("Ninja Profile", user_name) else None
	user_metadata = frappe.get_doc("User Metadata", user_name) if frappe.db.exists("User Metadata", user_name) else None
	partner = None
	
	if user_metadata:
		user_metadata.summary = user_metadata.summary if user_metadata.summary else ""
		if user_metadata.partner:
			partner = frappe.get_doc("Partner", user_metadata.partner) if frappe.db.exists("Partner", user_metadata.partner) else None
	
	return ninja_profile, user_metadata, partner


def _get_user_actions(user_name, since_creation=None, events_user=None):
	owner = events_user or user_name
	where_sql = "WHERE e.user = %s"
	params = [owner]
	if since_creation is not None:
		where_sql += " AND e.creation > %s"
		params.append(since_creation)
	actions = frappe.db.sql(f"""
		SELECT e.name AS event_id, e.title, e.type, e.category, e.description, e.location,
		       e.creation, e.date_of_action, e.highlight, e.verified_by, e.hours_invested,
			   e.attachment1, e.attachment2, l.district AS location_name
		FROM `tabEvents` e
		LEFT JOIN `tabLocation` l ON l.name = e.location
		{where_sql}
		ORDER BY (e.date_of_action IS NULL), e.date_of_action DESC, e.creation DESC
	""", tuple(params), as_dict=True)

	highlighted = {'title': '', 'description': ''}
	from solve_ninja.api.events_metadata import get_metadata_map_for_events

	meta_map = get_metadata_map_for_events([a.event_id for a in actions if a.get("event_id")])
	for action in actions:
		action.review_exists = frappe.db.exists("Events Review", {"events": action.event_id, "status": "Accepted"})
		if action.review_exists:
			action.review = frappe.get_doc("Events Review", action.review_exists)
		meta = meta_map.get(action.event_id) or {}
		action.is_pinned = bool(meta.get("is_pinned"))
		# Prefer free-text location from Events Metadata for the grid/frontend.
		action.metadata_location = meta.get("location") or ""
		action.views = cint(meta.get("view_count"))
		action.view_count = action.views
		if cint(action.highlight):
			highlighted = {'title': action.title, 'description': action.description}

	return actions, highlighted

def _get_skill_assignment_log(user):
	skill_assignment_logs = frappe.get_all("Energy Point Log",
		filters={"user": user, "type": "Auto", "reverted": 0, "reference_doctype": "Events"},
		fields=["name", "points", "reason", "reference_doctype","reference_name", "badge", "microskill", "microskill", "creation"])
	
	for skill_assignment_log in skill_assignment_logs:
		if skill_assignment_log.microskill:
			skill_assignment_log.microskill = frappe.db.get_value("Microskill", skill_assignment_log.microskill, ["title", "level", "description"], as_dict=1)
	
	return skill_assignment_logs


def _portfolio_skills_by_event_from_logs(logs) -> dict:
	"""Map Events name -> list of PortfolioSkill (same shape for full and incremental loads)."""
	skills_by_event = {}
	for log in logs:
		ref = log.get("reference_name")
		if ref not in skills_by_event:
			skills_by_event[ref] = []
		skills_by_event[ref].append(UserPortfolio.PortfolioSkill(
			name=log.get("badge") or "",
			label=log.get("badge") or "",
			relevance=log.get("reason") or "",
		))
	return skills_by_event


def _portfolio_actions_from_raw(actions_raw, skills_by_event) -> list:
	rows = []
	for action in actions_raw:
		hours = float(action.get("hours_invested") or 0)
		rows.append(UserPortfolio.PortfolioAction(
			title=action.get("title") or "",
			description=(action.get("description") or "")[:500],
			hours_invested=hours,
			category=action.get("category") or "",
			type=action.get("type") or "",
			skills=skills_by_event.get(action.get("event_id"), []),
		))
	return rows


def _build_user_portfolio(
	user_name: str,
	since_creation=None,
	events_user=None,
) -> UserPortfolio:
	"""
	Build a UserPortfolio from a user's actions and skill assignment log.
	Used by _generate_profile_summary (LLM prompt input).

	If since_creation is set, only events with creation > since_creation appear in
	`actions`, but total_hours_invested and total_actions are computed over all events
	for the same Events.user key (events_user or user_name).
	"""
	user_doc = frappe.db.get_value("User", user_name, ["first_name"], as_dict=True)
	first_name = (user_doc and user_doc.get("first_name")) or ""

	owner = events_user or user_name
	actions_raw, _ = _get_user_actions(
		user_name, since_creation=since_creation, events_user=events_user
	)

	if since_creation is None:
		skills_by_event = _portfolio_skills_by_event_from_logs(
			_get_skill_assignment_log(user_name)
		)
		actions = _portfolio_actions_from_raw(actions_raw, skills_by_event)
		total_hours_invested = sum(a.hours_invested for a in actions)
		return UserPortfolio(
			first_name=first_name,
			actions=actions,
			total_hours_invested=total_hours_invested,
			total_actions=len(actions),
		)

	totals = frappe.db.sql("""
		SELECT COUNT(*) AS c, COALESCE(SUM(e.hours_invested), 0) AS h
		FROM `tabEvents` e
		WHERE e.user = %s
	""", (owner,), as_dict=True)[0]
	total_actions = int(totals.get("c") or 0)
	total_hours_invested = float(totals.get("h") or 0)

	event_ids = [a.get("event_id") for a in actions_raw if a.get("event_id")]
	if not event_ids:
		skills_by_event = {}
	else:
		incremental_logs = frappe.get_all(
			"Energy Point Log",
			filters={
				"user": user_name,
				"type": "Auto",
				"reverted": 0,
				"reference_doctype": "Events",
				"reference_name": ["in", event_ids],
			},
			fields=["reference_name", "badge", "reason"],
		)
		skills_by_event = _portfolio_skills_by_event_from_logs(incremental_logs)

	actions = _portfolio_actions_from_raw(actions_raw, skills_by_event)

	return UserPortfolio(
		first_name=first_name,
		actions=actions,
		total_hours_invested=total_hours_invested,
		total_actions=total_actions,
	)


def _get_user_badges(user_name):
	user_badges = frappe.db.get_all(
		'User badge',
		filters={'user': user_name, 'active': 1},
		fields=['badge', 'badge_count']
	)

	skills = []
	partners = []

	for user_badge in user_badges:
		badge_doc = frappe.get_doc('Badge', user_badge.badge)
		tags = badge_doc.get_tags()

		if 'skill' in tags:
			skills.append({
				"name": badge_doc.title,
				"image": badge_doc.icon,
				"badge_count": user_badge.badge_count
			})
		if 'Partners' in tags:
			partners.append({
				"name": badge_doc.title,
				"image": badge_doc.icon,
				"badge_count": user_badge.badge_count
			})

	return skills, partners


def get_user_reviews(user_name):
    reviews = frappe.get_all(
        "User Review",
        filters={"user": user_name, "status": "Accepted"},
        fields=["review_title", "reviewer_name", "desigantion", "comment", "organisation"]
    )

    # Replace empty/None values with "Not Available"
    for review in reviews:
        for field in review:
            if not review[field]:
                review[field] = "Not Available"
    return reviews


def get_user_superheroes(user_name):
	categories = frappe.db.sql("""
		SELECT e.category AS category, COUNT(*) 
		FROM `tabEvents` e
		WHERE e.user = %s
		GROUP BY 1
		ORDER BY 2 DESC
		LIMIT 3
	""", user_name, as_dict=True)

	superheroes = []
	for cat in categories:
		if cat.category:
			cat_doc = frappe.get_doc('Event Category', cat.category)
			superheroes.append({
				'name': cat_doc.name,
				'image': cat_doc.icon
			})

	return superheroes


@frappe.whitelist()
def update_user_summary(username, summary):
	"""
	Update the summary field in User Metadata for a given user.
	
	Args:
		username (str): Username or email of the user
		summary (str): Summary text to update
	
	Returns:
		dict: Success response with updated summary
	"""
	try:
		# Validate input parameters
		if not username:
			frappe.throw(_("Username is required"))
		
		if not summary:
			frappe.throw(_("Summary is required"))
		
		# Load user to validate existence and permissions
		user = load_user(username)
		require_act_for(user.name)
		
		# Get or create User Metadata
		if frappe.db.exists("User Metadata", user.name):
			user_metadata = frappe.get_doc("User Metadata", user.name)
		else:
			user_metadata = frappe.get_doc({
				"doctype": "User Metadata",
				"user": user.name
			})
		
		# Update summary
		user_metadata.summary = summary
		user_metadata.save(ignore_permissions=True)
		
		return {
			"success": True,
			"message": _("Summary updated successfully"),
			"summary": summary,
			"user": user.name
		}
		
	except frappe.DoesNotExistError:
		frappe.throw(_("User not found"))
	except frappe.PermissionError:
		frappe.throw(_("Permission denied"))
	except Exception as e:
		frappe.log_error(f"Error updating user summary: {str(e)}")
		frappe.throw(_("An error occurred while updating the summary"))
