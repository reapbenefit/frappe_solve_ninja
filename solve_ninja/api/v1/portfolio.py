# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Public profiles without private fields.

Built from Frappe's own data when "Use Frappe for profiles" is on, otherwise by CMP.
"""

from urllib.parse import quote

import frappe
from frappe import _

from solve_ninja.access import hide_private, limit_visitors
from solve_ninja.api.single_message_action import _cmp, _setting
from solve_ninja.services.profile_builder import build_profile

CACHE_SECONDS = 60


@frappe.whitelist(allow_guest=True, methods=["GET"])
def get_portfolio(username: str = ""):
	"""Profile, actions and skills of one person, without their email or AI chats."""
	user = frappe.db.get_value("User", {"username": username}, "name") if username else None
	if not user or user in ("Administrator", "Guest"):
		frappe.throw(_("Profile not found"), frappe.DoesNotExistError)
	if _setting("use_frappe_profiles"):
		return _profile_from_frappe(user, username)

	key = f"cmp_portfolio:{username}"
	# People see their own changes at once.
	data = None if user == frappe.session.user else frappe.cache.get_value(key)
	if not data:
		data = _without_private_data(_fetch(username))
		frappe.cache.set_value(key, data, expires_in_sec=CACHE_SECONDS)
	return data


def _profile_from_frappe(user, username):
	if not frappe.db.get_value("User", user, "enabled"):
		frappe.throw(_("Profile not found"), frappe.DoesNotExistError)
	# People see their own changes at once, with the contact details they wrote themselves.
	if user == frappe.session.user:
		return hide_private(build_profile(user, hide=False))

	key = f"frappe_portfolio:{username}"
	data = frappe.cache.get_value(key)
	if not data:
		limit_visitors("get_portfolio", limit=3000)
		data = hide_private(build_profile(user))
		frappe.cache.set_value(key, data, expires_in_sec=CACHE_SECONDS)
	return data


# CMP calls this site back while it builds a profile. Without this limit, a few profiles at once would
# use every web worker and wait for each other. Waiting here would use a worker too, so refuse at once
# with a 503: the website waits and tries again.
@frappe.concurrent_limit(limit=2, wait_timeout=0)
def _fetch(username):
	limit_visitors("get_portfolio", limit=3000)
	try:
		return _cmp("GET", f"/portfolio/{quote(username, safe='')}", timeout=20) or {}
	except Exception:
		frappe.log_error(title="CMP profile could not be loaded")
		frappe.throw(_("Could not load this profile. Please try again."))


def _without_private_data(data):
	data = hide_private(data)
	for action in data.get("actions") or []:
		action.pop("chat_history", None)
	return data
