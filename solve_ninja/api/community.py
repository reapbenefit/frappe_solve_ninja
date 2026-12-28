# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""
Community marketplace feed APIs (public actions across users).
"""

import frappe
from frappe.utils import cint

from solve_ninja.access import hide_contacts
from solve_ninja.api.events_metadata import get_metadata_map_for_events
from solve_ninja.api.marketplace_utils import (
	fetch_authors,
	public_file_url,
	skills_by_event_ids,
)


DEFAULT_LIMIT = 20
MAX_LIMIT = 50
DESCRIPTION_MAX_LEN = 280


def _truncate(text, max_len=DESCRIPTION_MAX_LEN):
	if not text:
		return ""
	text = str(text).strip()
	if len(text) <= max_len:
		return text
	return text[: max_len - 1].rstrip() + "…"


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def get_public_actions(limit_start=0, limit=DEFAULT_LIMIT):
	"""
	Guest-readable paginated feed of recent public actions (Events) across users.

	Ordered like profile actions:
	(date_of_action IS NULL), date_of_action DESC, creation DESC.

	Returns lean card fields for Community Actions + links:
	- event_id → action detail
	- author.username → /m/profile/:username
	- skills → badges unlocked for that action (from Energy Point Log)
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
	authors = fetch_authors(
		{row.author_user for row in rows if row.author_user},
		enabled_only=True,
	)
	skills_map = skills_by_event_ids(event_ids)

	# Hide before shortening, so a cut-off number is not missed.
	public_text = hide_contacts if frappe.session.user == "Guest" else (lambda text: text)
	actions = []
	for row in rows:
		author_doc = authors.get(row.author_user)
		if not author_doc:
			continue

		meta = meta_map.get(row.event_id) or {}
		location = (meta.get("location") or "").strip() or (row.location_name or "") or ""

		view_count = cint((meta or {}).get("view_count"))
		actions.append(
			{
				"event_id": row.event_id,
				"title": public_text(row.title) or "",
				"description": _truncate(public_text(row.description)),
				"type": row.type or "",
				"category": row.category or "",
				"date_of_action": row.date_of_action,
				"creation": row.creation,
				"attachment1": public_file_url(row.attachment1),
				"attachment2": public_file_url(row.attachment2),
				"location": public_text(location),
				"views": view_count,
				"view_count": view_count,
				"author": {
					"username": author_doc.username,
					"full_name": author_doc.full_name or "",
					"first_name": author_doc.first_name or "",
					"user_image": public_file_url(author_doc.user_image),
				},
				"skills": skills_map.get(row.event_id) or [],
			}
		)

	return {"actions": actions, "limit_start": limit_start, "limit": limit}
