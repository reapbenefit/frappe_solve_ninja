# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""
Shared helpers for Marketplace feed / Saved / Community Help card APIs.

Keep these free of whitelisted endpoints — call from community, saved, help, etc.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set

import frappe
from frappe import _
from frappe.utils import cint, get_url, getdate

from solve_ninja.access import hide_contact_names


def reject_guest():
	if not frappe.session.user or frappe.session.user == "Guest":
		frappe.throw(_("Login required"), frappe.PermissionError)


def public_file_url(path: Optional[str]) -> Optional[str]:
	if not path:
		return None
	if str(path).startswith("http://") or str(path).startswith("https://"):
		return path
	return f"{get_url()}{path}"


def fetch_authors(
	user_ids: Iterable[str],
	*,
	enabled_only: bool = False,
) -> Dict[str, Dict[str, Any]]:
	"""Batch-load public User fields keyed by User.name."""
	ids = {u for u in user_ids if u}
	if not ids:
		return {}
	filters: Dict[str, Any] = {"name": ["in", list(ids)]}
	if enabled_only:
		filters["enabled"] = 1
	rows = frappe.get_all(
		"User",
		filters=filters,
		fields=["name", "username", "full_name", "first_name", "user_image"],
	)
	return {row.name: row for row in hide_contact_names(rows)}


def skills_by_event_ids(event_ids: Iterable[str]) -> Dict[str, List[Dict[str, str]]]:
	"""
	Batch-load badge skills for Events from Energy Point Log.

	Returns event_id -> [{name, label}, ...] (deduped; empty badge skipped).
	Missing event ids get [].
	"""
	ids = [eid for eid in event_ids if eid]
	if not ids:
		return {}

	logs = frappe.get_all(
		"Energy Point Log",
		filters={
			"type": "Auto",
			"reverted": 0,
			"reference_doctype": "Events",
			"reference_name": ["in", ids],
		},
		fields=["reference_name", "badge"],
		order_by="creation asc",
	)

	skills_by_event: Dict[str, List[Dict[str, str]]] = {eid: [] for eid in ids}
	seen: Dict[str, Set[str]] = {eid: set() for eid in ids}

	for log in logs:
		ref = log.get("reference_name")
		badge = (log.get("badge") or "").strip()
		if not ref or not badge or ref not in seen:
			continue
		if badge in seen[ref]:
			continue
		seen[ref].add(badge)
		skills_by_event[ref].append({"name": badge, "label": badge})

	return skills_by_event


def format_posted_label(value) -> str:
	"""e.g. 8th May 2026 — shared card date label."""
	if not value:
		return ""
	d = getdate(value)
	day = d.day
	suffix = (
		"st"
		if day % 10 == 1 and day != 11
		else "nd"
		if day % 10 == 2 and day != 12
		else "rd"
		if day % 10 == 3 and day != 13
		else "th"
	)
	months = [
		"January",
		"February",
		"March",
		"April",
		"May",
		"June",
		"July",
		"August",
		"September",
		"October",
		"November",
		"December",
	]
	return f"{day}{suffix} {months[d.month - 1]} {d.year}"


# --- Milestone Theme catalog (Event Category → folder) --------------------

UNSURE_THEME_TITLE = "Unsure"
MILESTONE_THEME_CACHE_KEY = "milestone_theme_catalog_v1"


def get_milestone_theme_catalog(*, use_cache: bool = True) -> Dict[str, Any]:
	"""
	Active Milestone Theme catalog + Event Category → theme map.

	Returns:
	  {
	    "themes": [{id, title, color, icon, sort_order}, ...]  # sorted
	    "category_to_theme": {event_category_name: theme_id, ...}
	    "unsure_theme_id": str | None
	  }
	"""
	cache = frappe.cache()
	if use_cache:
		cached = cache.get_value(MILESTONE_THEME_CACHE_KEY)
		if cached:
			return cached

	if not frappe.db.exists("DocType", "Milestone Theme"):
		empty = {"themes": [], "category_to_theme": {}, "unsure_theme_id": None}
		return empty

	theme_rows = frappe.get_all(
		"Milestone Theme",
		filters={"is_active": 1},
		fields=["name", "title", "color", "icon", "sort_order"],
		order_by="sort_order asc, title asc",
	)
	themes = [
		{
			"id": row.name,
			"title": row.title or row.name,
			"color": row.color or "",
			"icon": row.icon or "book",
			"sort_order": cint(row.sort_order),
		}
		for row in theme_rows
	]
	theme_ids = [t["id"] for t in themes]
	category_to_theme: Dict[str, str] = {}

	if theme_ids:
		mapped = frappe.get_all(
			"Milestone Theme Category",
			filters={"parent": ["in", theme_ids], "parenttype": "Milestone Theme"},
			fields=["parent", "event_category"],
		)
		for row in mapped:
			category = (row.event_category or "").strip()
			if category and category not in category_to_theme:
				category_to_theme[category] = row.parent

	unsure_theme_id = None
	for theme in themes:
		if theme["title"] == UNSURE_THEME_TITLE or theme["id"] == UNSURE_THEME_TITLE:
			unsure_theme_id = theme["id"]
			break

	catalog = {
		"themes": themes,
		"category_to_theme": category_to_theme,
		"unsure_theme_id": unsure_theme_id,
	}
	if use_cache:
		cache.set_value(MILESTONE_THEME_CACHE_KEY, catalog, expires_in_sec=300)
	return catalog


def resolve_theme_id_for_category(
	category: Optional[str],
	catalog: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
	"""Map an Event Category to a Milestone Theme id; unmapped/blank → Unsure."""
	catalog = catalog or get_milestone_theme_catalog()
	category = (category or "").strip()
	if category and category in catalog["category_to_theme"]:
		return catalog["category_to_theme"][category]
	return catalog.get("unsure_theme_id")


def skill_counts_by_event_ids(event_ids: Iterable[str]) -> Dict[str, int]:
	"""
	Distinct non-blank Auto badge count per event (same rules as skills_by_event_ids).
	"""
	ids = [eid for eid in event_ids if eid]
	if not ids:
		return {}

	rows = frappe.db.sql(
		"""
		SELECT reference_name AS event_id, COUNT(DISTINCT badge) AS skill_count
		FROM `tabEnergy Point Log`
		WHERE type = 'Auto'
			AND IFNULL(reverted, 0) = 0
			AND reference_doctype = 'Events'
			AND reference_name IN %(ids)s
			AND IFNULL(TRIM(badge), '') != ''
		GROUP BY reference_name
		""",
		{"ids": ids},
		as_dict=True,
	)
	counts = {eid: 0 for eid in ids}
	for row in rows:
		counts[row.event_id] = cint(row.skill_count)
	return counts
