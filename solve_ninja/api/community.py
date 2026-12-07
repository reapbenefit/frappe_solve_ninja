# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""
Community marketplace feed APIs (public actions across users).
"""

import frappe
from frappe import _
from frappe.utils import cint, get_url

from solve_ninja.api.events_metadata import get_metadata_map_for_events


DEFAULT_LIMIT = 20
MAX_LIMIT = 50
DESCRIPTION_MAX_LEN = 280


def _public_file_url(path):
	if not path:
		return None
	if str(path).startswith("http://") or str(path).startswith("https://"):
		return path
	return f"{get_url()}{path}"


def _truncate(text, max_len=DESCRIPTION_MAX_LEN):
	if not text:
		return ""
	text = str(text).strip()
	if len(text) <= max_len:
		return text
	return text[: max_len - 1].rstrip() + "…"


def _fetch_authors(user_ids):
	"""Batch-load public author fields for Events.user values."""
	if not user_ids:
		return {}
	rows = frappe.get_all(
		"User",
		filters={"name": ["in", list(user_ids)], "enabled": 1},
		fields=["name", "username", "full_name", "first_name", "user_image"],
	)
	return {row.name: row for row in rows}


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def get_public_actions(limit_start=0, limit=DEFAULT_LIMIT):
	"""
	Guest-readable paginated feed of recent public actions (Events) across users.

	Ordered like profile actions:
	(date_of_action IS NULL), date_of_action DESC, creation DESC.

	Returns lean card fields for Community Actions + links:
	- event_id → action detail
	- author.username → /m/profile/:username
	"""
	limit_start = max(cint(limit_start) or 0, 0)
	limit = min(max(cint(limit) or DEFAULT_LIMIT, 1), MAX_LIMIT)

	rows = frappe.db.sql(
		"""
		SELECT
			e.name AS event_id,
			e.title,
			e.description,
			e.type,
			e.category,
			e.date_of_action,
			e.creation,
			e.attachment1,
			e.attachment2,
			e.user AS author_user,
			l.district AS location_name
		FROM `tabEvents` e
		INNER JOIN `tabUser` u
			ON u.name = e.user
			AND u.enabled = 1
			AND COALESCE(u.username, '') != ''
		LEFT JOIN `tabLocation` l ON l.name = e.location
		WHERE e.user NOT IN ('Administrator', 'Guest')
		ORDER BY (e.date_of_action IS NULL), e.date_of_action DESC, e.creation DESC
		LIMIT %s OFFSET %s
		""",
		(limit, limit_start),
		as_dict=True,
	)

	if not rows:
		return {"actions": [], "limit_start": limit_start, "limit": limit}

	event_ids = [row.event_id for row in rows]
	meta_map = get_metadata_map_for_events(event_ids)
	authors = _fetch_authors({row.author_user for row in rows if row.author_user})

	actions = []
	for row in rows:
		author_doc = authors.get(row.author_user)
		if not author_doc:
			continue

		meta = meta_map.get(row.event_id) or {}
		location = (meta.get("location") or "").strip() or (row.location_name or "") or ""

		actions.append(
			{
				"event_id": row.event_id,
				"title": row.title or "",
				"description": _truncate(row.description),
				"type": row.type or "",
				"category": row.category or "",
				"date_of_action": row.date_of_action,
				"creation": row.creation,
				"attachment1": _public_file_url(row.attachment1),
				"attachment2": _public_file_url(row.attachment2),
				"location": location,
				"author": {
					"username": author_doc.username,
					"full_name": author_doc.full_name or "",
					"first_name": author_doc.first_name or "",
					"user_image": _public_file_url(author_doc.user_image),
				},
			}
		)

	return {"actions": actions, "limit_start": limit_start, "limit": limit}
