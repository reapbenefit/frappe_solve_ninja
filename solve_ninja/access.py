# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Who may see or change a person's data. A user's ID contains their phone number."""

import hmac
import json
import re
from urllib.parse import urlparse

import frappe
from frappe import _
from frappe.model.base_document import BaseDocument
from frappe.utils import cint

from solve_ninja.utils import find_user_by_mobile

# Left out when a profile is shown to somebody else.
PRIVATE_KEYS = frozenset(
	{
		"email", "email_id", "mobile", "mobile_no", "phone", "wa_id", "birth_date", "dob", "gender", "age",
		"year_of_birth", "pincode", "user", "owner", "modified_by", "last_active_date_bot",
		"allowed_organizations", "acquisition_source_category", "acquisition_source_subcategory",
		"acquisition_source_name", "acquisition_source_unique_id",
	}
)  # fmt: skip
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# Indian mobile numbers: 10 digits starting with 6-9, with or without +91 / 0, written together or in groups.
PHONE = re.compile(
	r"(?<!\d)(?:(?:\+?91|0)[\s.-]?)?"
	r"[6-9](?:\d{9}|\d{4}[\s.-]\d{5}|\d{2}[\s.-]\d{3}[\s.-]\d{4}|\d{3}[\s.-]\d{3}[\s.-]\d{3})(?!\d)"
)


def is_service():
	"""True for administrators and for the CMP and WhatsApp accounts, which are System Managers."""
	return "System Manager" in frappe.get_roles()


def may_act_for(user):
	"""True when the caller is this user, or a service."""
	return bool(user) and frappe.session.user != "Guest" and (frappe.session.user == user or is_service())


def require_act_for(user):
	if not may_act_for(user):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


def require_own_mobile():
	"""Allow a request about a mobile number only from its owner or a service."""
	if is_service():
		return
	mobiles = [frappe.form_dict.get("mobile")]
	try:
		# Check the body as well as the form: the function may read either one.
		mobiles.append(json.loads(frappe.request.data).get("mobile"))
	except (AttributeError, TypeError, ValueError):
		pass
	mobiles = [str(mobile) for mobile in mobiles if mobile]
	if not mobiles:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	for mobile in mobiles:
		require_act_for(find_user_by_mobile(mobile)[0])


def require_whatsapp():
	"""
	Allow only the WhatsApp flows (Glific) or a service.

	Glific must send the site config value `whatsapp_secret` in the X-Whatsapp-Secret header.
	Until `whatsapp_secret` is set the functions stay open, so set it before going live.
	"""
	if frappe.conf.get("whatsapp_secret") and not is_service() and not has_whatsapp_secret():
		frappe.throw(_("Not permitted"), frappe.PermissionError)


def has_whatsapp_secret():
	"""True when the request carries the configured WhatsApp secret. Always False until one is configured."""
	secret = frappe.conf.get("whatsapp_secret")
	request = getattr(frappe.local, "request", None)
	sent = (request.headers.get("X-Whatsapp-Secret") if request else None) or ""
	return bool(secret) and hmac.compare_digest(sent.encode(), str(secret).encode())


def is_trusted_link(url):
	"""True for a page on this site or on solveninja.org, so a login never forwards elsewhere."""
	if url.startswith("/"):
		return not url.startswith(("//", "/\\"))
	parts = urlparse(url)
	host = parts.hostname or ""
	own = urlparse(frappe.utils.get_url()).hostname
	return (
		parts.scheme in ("http", "https")
		and "\\" not in url
		and (host in (own, "solveninja.org") or host.endswith(".solveninja.org"))
	)


def save_review(doctype, data):
	"""Save a reviewer's answer. The link holds a random review ID and works until it is accepted."""
	data = json.loads(data) if isinstance(data, str) else data
	name = data.get("review")
	if not isinstance(name, str) or not frappe.db.exists(doctype, name):
		frappe.throw(_("Invalid Review."))
	review = frappe.get_doc(doctype, name)
	if review.status == "Accepted":
		frappe.throw(_("Review already Submitted."), frappe.PermissionError)
	if data.get("status") and data["status"] not in ("Pending", "Accepted", "Rejected"):
		frappe.throw(_("Invalid Review."))

	# The action review page sends "desigantion".
	data["designation"] = data.get("designation") or data.get("desigantion")
	fields = ("reviewer_name", "designation", "organisation", "email", "status", "comment", "review_title", "rating")
	review.update({field: data[field] for field in fields if data.get(field) is not None})
	review.flags.ignore_permissions = 1
	review.save()
	return {"review": review.name, "status": review.status}


def is_trusted_caller():
	"""A service, or WhatsApp with the secret."""
	return is_service() or has_whatsapp_secret()


def require_trusted_caller():
	"""For functions no website uses and that cost money or reveal data."""
	if not is_trusted_caller():
		frappe.throw(_("Not permitted"), frappe.PermissionError)


def limit_visitors(name, limit, seconds=60 * 60):
	"""Limit calls per internet address. Many people can share one address, so keep `limit` high."""
	if not is_trusted_caller():
		limit_calls(name, caller_address(), limit, seconds)


def limit_calls(name, identity, limit, seconds):
	"""Refuse more than `limit` calls per `identity` in `seconds`."""
	key = frappe.cache.make_key(f"limit:{name}:{identity}")
	# Create the counter with its expiry in one step, then count this call.
	frappe.cache.set(key, 0, ex=seconds, nx=True)
	if frappe.cache.incrby(key, 1) > limit:
		frappe.throw(_("Too many attempts. Please try again later."), frappe.TooManyRequestsError)


def page_bounds(page_length, start, default=100, most=100):
	"""Safe page size and offset for public lists, so nobody gets every member in one reply."""
	return min(max(cint(page_length), 0) or default, most), max(cint(start), 0)


def caller_address():
	return getattr(frappe.local, "request_ip", None) or "unknown"


def public_name(name):
	"""A name safe to show anyone: some members only have their phone number or email as a name."""
	name = str(name or "").strip()
	if EMAIL.search(name) or len(re.sub(r"\D", "", name)) >= 10:
		return "Solve Ninja"
	return name


def hide_contacts(text):
	"""Text without phone numbers or email addresses."""
	return PHONE.sub("[hidden]", EMAIL.sub("[hidden]", text)) if isinstance(text, str) else text


def hide_private(data):
	"""Copy of `data` without private fields, user IDs or email addresses."""
	if isinstance(data, BaseDocument):
		data = data.as_dict()
	if isinstance(data, dict):
		return frappe._dict(
			{
				key: hide_private(value)
				for key, value in data.items()
				if key not in PRIVATE_KEYS and not (isinstance(value, str) and EMAIL.fullmatch(value.strip()))
			}
		)
	if isinstance(data, list | tuple):
		return [hide_private(value) for value in data]
	return data
