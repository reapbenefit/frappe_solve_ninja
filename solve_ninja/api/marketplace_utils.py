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
from frappe.utils import get_url, getdate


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
	return {row.name: row for row in rows}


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
