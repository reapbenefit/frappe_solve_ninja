# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""
Milestone Theme folder APIs for Marketplace profile.

Summary returns theme folders with action/skill counts (no action payload).
Theme actions are paginated and enrich skills via shared marketplace helpers.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Set

import frappe
from frappe import _
from frappe.utils import cint

from solve_ninja.api.events_metadata import get_metadata_map_for_events
from solve_ninja.api.marketplace_utils import (
	get_milestone_theme_catalog,
	public_file_url,
	resolve_theme_id_for_category,
	skills_by_event_ids,
)
from solve_ninja.access import hide_contacts
from solve_ninja.api.profile import PUBLIC_ACTIONS_MAX, disallow_special_users, load_user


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


def _load_profile_user(username):
	"""User IDs contain phone numbers, so visitors may only look people up by username."""
	if frappe.session.user == "Guest" and (not username or username == "me" or "@" in str(username)):
		frappe.throw(_("Login required"), frappe.PermissionError)
	user = load_user(username)
	disallow_special_users(user.name)
	return user


def _user_event_rows(user_name: str) -> List[Dict[str, Any]]:
	# Import accounts own hundreds of thousands of actions: visitors must not be able to load them.
	if frappe.session.user == "Guest" and frappe.db.count("Events", {"user": user_name}) > PUBLIC_ACTIONS_MAX:
		return []
	return frappe.db.sql(
		"""
		SELECT
			e.name AS event_id,
			e.title,
			e.description,
			e.type,
			e.category,
			e.date_of_action,
			e.creation,
			e.hours_invested,
			e.attachment1,
			e.attachment2,
			l.district AS location_name
		FROM `tabEvents` e
		LEFT JOIN `tabLocation` l ON l.name = e.location
		WHERE e.user = %s
		ORDER BY (e.date_of_action IS NULL), e.date_of_action DESC, e.creation DESC
		""",
		(user_name,),
		as_dict=True,
	)


def _distinct_skills_by_theme(
	event_ids_by_theme: Dict[str, List[str]],
) -> Dict[str, int]:
	"""Count distinct badges across all events in each theme."""
	all_ids: List[str] = []
	for ids in event_ids_by_theme.values():
		all_ids.extend(ids)
	all_ids = list({eid for eid in all_ids if eid})
	if not all_ids:
		return {theme_id: 0 for theme_id in event_ids_by_theme}

	# event → set(badges) via shared helper rules
	skills_map = skills_by_event_ids(all_ids)
	counts: Dict[str, int] = {}
	for theme_id, ids in event_ids_by_theme.items():
		badges: Set[str] = set()
		for eid in ids:
			for skill in skills_map.get(eid) or []:
				name = (skill.get("name") or "").strip()
				if name:
					badges.add(name)
		counts[theme_id] = len(badges)
	return counts


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def get_milestone_themes_summary(username=None):
	"""
	Return active Milestone Themes with action_count and skill_count for a user.

	Folders are config-driven (Milestone Theme DocType). Actions are grouped by
	Events.category → mapped theme; unmapped/blank categories go to Unsure.
	"""
	user = _load_profile_user(username)

	catalog = get_milestone_theme_catalog()
	themes = catalog.get("themes") or []
	if not themes:
		return {"themes": [], "username": user.username}

	rows = _user_event_rows(user.name)
	event_ids_by_theme: Dict[str, List[str]] = defaultdict(list)

	for row in rows:
		theme_id = resolve_theme_id_for_category(row.get("category"), catalog)
		if not theme_id:
			continue
		event_ids_by_theme[theme_id].append(row.event_id)

	skill_counts = _distinct_skills_by_theme(event_ids_by_theme)

	payload = []
	for theme in themes:
		theme_id = theme["id"]
		action_ids = event_ids_by_theme.get(theme_id) or []
		payload.append(
			{
				"id": theme_id,
				"title": theme["title"],
				"color": theme.get("color") or "",
				"icon": theme.get("icon") or "book",
				"sort_order": theme.get("sort_order") or 0,
				"action_count": len(action_ids),
				"skill_count": skill_counts.get(theme_id, 0),
			}
		)

	return {"themes": payload, "username": user.username}


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def get_milestone_theme_actions(username=None, theme=None, limit=DEFAULT_LIMIT, offset=0):
	"""
	Paginated actions for one Milestone Theme folder for a user.

	Uses skills_by_event_ids + Events Metadata (same as community/saved cards).
	"""
	user = _load_profile_user(username)

	theme_id = (theme or "").strip()
	if not theme_id:
		frappe.throw(_("theme is required"), frappe.ValidationError)

	catalog = get_milestone_theme_catalog()
	theme_meta = next((t for t in catalog.get("themes") or [] if t["id"] == theme_id), None)
	if not theme_meta:
		frappe.throw(_("Milestone Theme not found or inactive"), frappe.DoesNotExistError)

	limit = min(max(cint(limit) or DEFAULT_LIMIT, 1), MAX_LIMIT)
	offset = max(cint(offset) or 0, 0)

	rows = _user_event_rows(user.name)
	matched = [
		row
		for row in rows
		if resolve_theme_id_for_category(row.get("category"), catalog) == theme_id
	]
	total = len(matched)
	page = matched[offset : offset + limit]

	if not page:
		return {
			"theme": theme_id,
			"title": theme_meta["title"],
			"actions": [],
			"total": total,
			"limit": limit,
			"offset": offset,
		}

	event_ids = [row.event_id for row in page]
	meta_map = get_metadata_map_for_events(event_ids)
	skills_map = skills_by_event_ids(event_ids)

	# Hide before shortening, so a cut-off number is not missed.
	public_text = hide_contacts if frappe.session.user == "Guest" else (lambda text: text)
	actions = []
	for row in page:
		meta = meta_map.get(row.event_id) or {}
		location = (meta.get("location") or "").strip() or (row.location_name or "") or ""
		view_count = cint(meta.get("view_count"))
		actions.append(
			{
				"event_id": row.event_id,
				"title": public_text(row.title) or "",
				"description": _truncate(public_text(row.description)),
				"type": row.type or "",
				"category": row.category or "",
				"date_of_action": row.date_of_action,
				"creation": row.creation,
				"hours_invested": row.hours_invested,
				"attachment1": public_file_url(row.attachment1),
				"attachment2": public_file_url(row.attachment2),
				"location": public_text(location),
				"is_pinned": bool(meta.get("is_pinned")),
				"grid_position": meta.get("grid_position", 0),
				"views": view_count,
				"view_count": view_count,
				"skills": skills_map.get(row.event_id) or [],
			}
		)

	return {
		"theme": theme_id,
		"title": theme_meta["title"],
		"actions": actions,
		"total": total,
		"limit": limit,
		"offset": offset,
	}
