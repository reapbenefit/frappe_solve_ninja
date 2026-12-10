# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""
Marketplace post-login interests onboarding.

Options come from Milestone Theme (excluding Unsure).
Selections are stored on User Metadata for a future recommender.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from solve_ninja.api.marketplace_utils import (
	UNSURE_THEME_TITLE,
	get_milestone_theme_catalog,
	reject_guest,
)
from solve_ninja.api.profile_edit import get_or_create_user_metadata


MAX_ONBOARDING_INTERESTS = 3


def _session_user_name() -> str:
	reject_guest()
	user = frappe.session.user
	if not frappe.db.exists("User", user):
		frappe.throw(_("User not found"), frappe.DoesNotExistError)
	return user


def _parse_list(value) -> List[Any]:
	if value is None:
		return []
	if isinstance(value, str):
		value = json.loads(value)
	if not isinstance(value, list):
		frappe.throw(_("themes must be a list"), frappe.ValidationError)
	return value


def _onboarding_theme_options() -> List[Dict[str, Any]]:
	"""Active Milestone Themes for the interests grid (exclude Unsure)."""
	catalog = get_milestone_theme_catalog()
	options = []
	for theme in catalog.get("themes") or []:
		title = theme.get("title") or theme.get("id") or ""
		if title == UNSURE_THEME_TITLE or theme.get("id") == UNSURE_THEME_TITLE:
			continue
		options.append(
			{
				"id": theme["id"],
				"title": title,
				"color": theme.get("color") or "",
				"icon": theme.get("icon") or "book",
				"sort_order": theme.get("sort_order") or 0,
			}
		)
	return options


def _serialize_status(meta) -> Dict[str, Any]:
	selected = []
	for row in meta.get("onboarding_interests") or []:
		theme_id = (row.get("milestone_theme") or "").strip()
		if not theme_id:
			continue
		selected.append(
			{
				"id": theme_id,
				"title": theme_id,
			}
		)

	# Enrich titles from catalog when possible
	by_id = {t["id"]: t for t in (get_milestone_theme_catalog().get("themes") or [])}
	for item in selected:
		theme = by_id.get(item["id"])
		if theme:
			item["title"] = theme.get("title") or item["id"]
			item["color"] = theme.get("color") or ""
			item["icon"] = theme.get("icon") or "book"

	return {
		"completed": bool(cint(meta.get("marketplace_onboarding_completed"))),
		"completed_on": meta.get("marketplace_onboarding_completed_on"),
		"just_exploring": bool(cint(meta.get("marketplace_just_exploring"))),
		"selected_themes": selected,
	}


@frappe.whitelist(methods=["GET", "POST"])
def get_onboarding_interests_status():
	"""
	Login required. Used after login to decide /m/interests vs /m/start.
	"""
	user = _session_user_name()
	if not frappe.db.exists("User Metadata", user):
		return {
			"completed": False,
			"completed_on": None,
			"just_exploring": False,
			"selected_themes": [],
		}
	meta = frappe.get_doc("User Metadata", user)
	return _serialize_status(meta)


@frappe.whitelist(methods=["GET", "POST"])
def get_onboarding_interest_options():
	"""
	Login required. Milestone Theme tiles for interests onboarding.
	FE should add local-only 'Just exploring' if desired.
	"""
	_session_user_name()
	return {
		"themes": _onboarding_theme_options(),
		"max_selections": MAX_ONBOARDING_INTERESTS,
	}


@frappe.whitelist(methods=["POST"])
def save_onboarding_interests(themes=None, just_exploring=0):
	"""
	Login required. Persist onboarding picks and mark completed.

	Args:
	  themes: list of Milestone Theme names/ids (max 3). Ignored if just_exploring.
	  just_exploring: truthy → clear themes, set exploring flag.

	Skip with no picks: call with themes=[] and just_exploring=0.
	"""
	user = _session_user_name()
	just_exploring = cint(just_exploring)
	raw_themes = _parse_list(themes)

	theme_ids: List[str] = []
	if not just_exploring:
		seen = set()
		for item in raw_themes:
			if isinstance(item, dict):
				theme_id = (item.get("id") or item.get("name") or "").strip()
			else:
				theme_id = str(item or "").strip()
			if not theme_id or theme_id in seen:
				continue
			seen.add(theme_id)
			theme_ids.append(theme_id)

		if len(theme_ids) > MAX_ONBOARDING_INTERESTS:
			frappe.throw(
				_("Select at most {0} interests").format(MAX_ONBOARDING_INTERESTS),
				frappe.ValidationError,
			)

		allowed = {t["id"] for t in _onboarding_theme_options()}
		invalid = [t for t in theme_ids if t not in allowed]
		if invalid:
			frappe.throw(
				_("Invalid interest theme(s): {0}").format(", ".join(invalid)),
				frappe.ValidationError,
			)

	meta = get_or_create_user_metadata(user)
	meta.marketplace_just_exploring = 1 if just_exploring else 0
	meta.marketplace_onboarding_completed = 1
	meta.marketplace_onboarding_completed_on = now_datetime()
	meta.set("onboarding_interests", [])
	if not just_exploring:
		for theme_id in theme_ids:
			meta.append("onboarding_interests", {"milestone_theme": theme_id})

	meta.flags.ignore_permissions = True
	meta.save()
	frappe.db.commit()

	return _serialize_status(meta)
