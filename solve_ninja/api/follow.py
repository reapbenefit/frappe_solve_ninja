# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe import _

from solve_ninja.doc_events.follow import get_follow_counts


def _reject_guest():
	if not frappe.session.user or frappe.session.user == "Guest":
		frappe.throw(_("Login required"), frappe.PermissionError)


def _resolve_user(user_identifier):
	"""Resolve username or User name (email) to an enabled User name."""
	if not user_identifier:
		frappe.throw(_("User is required"), frappe.ValidationError)

	user_identifier = user_identifier.strip()

	if frappe.db.exists("User", user_identifier):
		user_name = user_identifier
	else:
		user_name = frappe.db.get_value("User", {"username": user_identifier}, "name")

	if not user_name:
		frappe.throw(_("User does not exist"), frappe.DoesNotExistError)

	if user_name in ("Administrator", "Guest"):
		frappe.throw(_("User not found or not allowed"), frappe.PermissionError)

	enabled = frappe.db.get_value("User", user_name, "enabled")
	if not enabled:
		frappe.throw(_("User does not exist or is disabled"), frappe.ValidationError)

	return user_name


def _follow_response(target_user, is_following):
	counts = get_follow_counts(target_user)
	return {
		"is_following": bool(is_following),
		"followers_count": counts["followers_count"],
		"following_count": counts["following_count"],
	}


@frappe.whitelist(methods=["POST"])
def follow_user(target_user):
	"""Follow target_user as the session user. Idempotent."""
	_reject_guest()
	source_user = frappe.session.user
	target_user = _resolve_user(target_user)

	if source_user == target_user:
		frappe.throw(_("You cannot follow yourself"), frappe.ValidationError)

	existing = frappe.db.exists(
		"Follow", {"source_user": source_user, "target_user": target_user}
	)
	if existing:
		return _follow_response(target_user, True)

	try:
		doc = frappe.get_doc(
			{
				"doctype": "Follow",
				"source_user": source_user,
				"target_user": target_user,
			}
		)
		doc.insert(ignore_permissions=True)
	except frappe.DuplicateEntryError:
		# Concurrent double-tap: treat as success
		pass
	except frappe.UniqueValidationError:
		pass

	return _follow_response(target_user, True)


@frappe.whitelist(methods=["POST"])
def unfollow_user(target_user):
	"""Unfollow target_user as the session user. Idempotent."""
	_reject_guest()
	source_user = frappe.session.user
	target_user = _resolve_user(target_user)

	follow_name = frappe.db.exists(
		"Follow", {"source_user": source_user, "target_user": target_user}
	)
	if follow_name:
		frappe.delete_doc("Follow", follow_name, ignore_permissions=True, force=True)

	return _follow_response(target_user, False)


@frappe.whitelist(methods=["GET", "POST"])
def is_following(target_user):
	"""Return whether the session user follows target_user."""
	_reject_guest()
	source_user = frappe.session.user
	target_user = _resolve_user(target_user)
	return {
		"is_following": bool(
			frappe.db.exists(
				"Follow", {"source_user": source_user, "target_user": target_user}
			)
		)
	}


def session_follows(target_user):
	"""Helper for profile payload: False for Guest / missing / self."""
	session_user = frappe.session.user
	if not session_user or session_user == "Guest" or not target_user:
		return False
	if session_user == target_user:
		return False
	return bool(
		frappe.db.exists(
			"Follow", {"source_user": session_user, "target_user": target_user}
		)
	)
