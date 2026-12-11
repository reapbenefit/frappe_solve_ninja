# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""Read stored badge lines for one event and badge. Does not call CMP or OpenAI."""

import frappe
from frappe import _


def _empty_line(event_id: str, badge: str) -> dict:
	return {"event_id": event_id, "badge": badge, "what_you_did": "", "how_you_can_say_it": ""}


def _action_is_public(event_id: str) -> bool:
	"""Same owner rule as the public actions feed. Does not look at anonymous."""
	found = frappe.db.sql(
		"""
		SELECT e.name
		FROM `tabEvents` e
		INNER JOIN `tabUser` u
			ON u.name = e.user
			AND u.enabled = 1
			AND COALESCE(u.username, '') != ''
		WHERE e.name = %s
			AND e.user NOT IN ('Administrator', 'Guest')
		LIMIT 1
		""",
		(event_id,),
	)
	return bool(found)


def _can_read_lines(event_id: str) -> bool:
	owner = frappe.db.get_value("Events", event_id, "user")
	if "System Manager" in frappe.get_roles():
		if not owner:
			frappe.throw(_("Event not found"), frappe.DoesNotExistError)
		return True
	if owner and frappe.session.user == owner:
		return True
	return _action_is_public(event_id)


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def get_action_badge_line(event_id=None, badge=None):
	"""
	Return the two sentences for one badge on one action.

	Empty strings when the row is missing, or when this caller would not see the action.
	"""
	event_id = (event_id or "").strip()
	badge = (badge or "").strip()
	if not event_id or not badge:
		frappe.throw(_("event_id and badge are required"), frappe.ValidationError)
	if not _can_read_lines(event_id):
		return _empty_line(event_id, badge)

	row = frappe.db.get_value(
		"Action Badge Line",
		{"event": event_id, "badge": badge},
		["what_you_did", "how_you_can_say_it"],
		as_dict=True,
	) or {}
	return {
		"event_id": event_id,
		"badge": badge,
		"what_you_did": row.get("what_you_did") or "",
		"how_you_can_say_it": row.get("how_you_can_say_it") or "",
	}
