# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""Marketplace Saved shelf APIs (personal bookmarks)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

import frappe
from frappe import _
from frappe.utils import cint, format_datetime, get_url, getdate

DOCTYPE = "Saved Item"
ITEM_TYPE_DOCTYPE = {
	"action": "Events",
	"event": "Solve Event",
}
DEFAULT_LIMIT = 20
MAX_LIMIT = 50


def _reject_guest():
	if not frappe.session.user or frappe.session.user == "Guest":
		frappe.throw(_("Login required"), frappe.PermissionError)


def _public_file_url(path: Optional[str]) -> Optional[str]:
	if not path:
		return None
	if str(path).startswith("http://") or str(path).startswith("https://"):
		return path
	return f"{get_url()}{path}"


def _normalize_item(item_type: Optional[str], item_id: Optional[str]):
	item_type = (item_type or "").strip().lower()
	item_id = str(item_id or "").strip()
	if item_type not in ITEM_TYPE_DOCTYPE:
		frappe.throw(_("item_type must be 'action' or 'event'"), frappe.ValidationError)
	if not item_id:
		frappe.throw(_("item_id is required"), frappe.ValidationError)
	return item_type, item_id


def _assert_target_exists(item_type: str, item_id: str):
	target_dt = ITEM_TYPE_DOCTYPE[item_type]
	if not frappe.db.exists(target_dt, item_id):
		frappe.throw(_("{0} not found").format(target_dt), frappe.DoesNotExistError)


def _format_posted_label(value) -> str:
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


def _fetch_authors(user_ids: Set[str]) -> Dict[str, Dict[str, Any]]:
	if not user_ids:
		return {}
	rows = frappe.get_all(
		"User",
		filters={"name": ["in", list(user_ids)]},
		fields=["name", "username", "full_name", "first_name", "user_image"],
	)
	return {row.name: row for row in rows}


def _hydrate_actions(item_ids: List[str]) -> Dict[str, Dict[str, Any]]:
	if not item_ids:
		return {}
	rows = frappe.get_all(
		"Events",
		filters={"name": ["in", item_ids]},
		fields=[
			"name",
			"title",
			"description",
			"type",
			"category",
			"date_of_action",
			"attachment1",
			"attachment2",
			"user",
			"creation",
		],
	)
	meta_rows = frappe.get_all(
		"Events Metadata",
		filters={"event": ["in", item_ids]},
		fields=["event", "location"],
	)
	meta_map = {r.event: (r.location or "") for r in meta_rows}
	authors = _fetch_authors({r.user for r in rows if r.user})
	out = {}
	for row in rows:
		author = authors.get(row.user) or {}
		image = _public_file_url(row.attachment1) or _public_file_url(row.attachment2)
		out[row.name] = {
			"title": row.title or "",
			"image": image,
			"date_label": _format_posted_label(row.date_of_action or row.creation),
			"city": meta_map.get(row.name) or "",
			"type": row.type or "",
			"category": row.category or "",
			"author": {
				"full_name": author.get("full_name")
				or author.get("first_name")
				or author.get("username")
				or "",
				"username": author.get("username") or "",
				"user_image": _public_file_url(author.get("user_image")),
			},
		}
	return out


def _hydrate_events(item_ids: List[str]) -> Dict[str, Dict[str, Any]]:
	if not item_ids:
		return {}
	rows = frappe.get_all(
		"Solve Event",
		filters={"name": ["in", item_ids]},
		fields=[
			"name",
			"title",
			"cover_image",
			"start_date_time",
			"end_date_time",
			"city",
			"mode",
			"type",
			"owner",
			"creation",
		],
	)
	authors = _fetch_authors({r.owner for r in rows if r.owner})
	out = {}
	for row in rows:
		author = authors.get(row.owner) or {}
		date_src = row.start_date_time or row.creation
		out[row.name] = {
			"title": row.title or "",
			"image": _public_file_url(row.cover_image),
			"date_label": (
				format_datetime(row.start_date_time)
				if row.start_date_time
				else _format_posted_label(row.creation)
			),
			"city": row.city or "",
			"type": row.type or "",
			"mode": row.mode or "",
			"author": {
				"full_name": author.get("full_name")
				or author.get("first_name")
				or author.get("username")
				or "",
				"username": author.get("username") or "",
				"user_image": _public_file_url(author.get("user_image")),
			},
		}
	return out


@frappe.whitelist(methods=["POST"])
def save(item_type=None, item_id=None):
	"""Save an action (Events) or event (Solve Event) to the session user's shelf. Idempotent."""
	_reject_guest()
	item_type, item_id = _normalize_item(item_type, item_id)
	_assert_target_exists(item_type, item_id)

	user = frappe.session.user
	existing = frappe.db.exists(
		DOCTYPE, {"user": user, "item_type": item_type, "item_id": item_id}
	)
	if existing:
		return {
			"saved": True,
			"id": existing,
			"item_type": item_type,
			"item_id": item_id,
		}

	try:
		doc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"user": user,
				"item_type": item_type,
				"item_id": item_id,
			}
		)
		doc.insert(ignore_permissions=True)
		return {
			"saved": True,
			"id": doc.name,
			"item_type": item_type,
			"item_id": item_id,
		}
	except (frappe.DuplicateEntryError, frappe.UniqueValidationError):
		existing = frappe.db.exists(
			DOCTYPE, {"user": user, "item_type": item_type, "item_id": item_id}
		)
		if existing:
			return {
				"saved": True,
				"id": existing,
				"item_type": item_type,
				"item_id": item_id,
			}
		raise
	except frappe.ValidationError:
		# Concurrent double-tap hit DocType "Already saved" validate
		existing = frappe.db.exists(
			DOCTYPE, {"user": user, "item_type": item_type, "item_id": item_id}
		)
		if existing:
			return {
				"saved": True,
				"id": existing,
				"item_type": item_type,
				"item_id": item_id,
			}
		raise


@frappe.whitelist(methods=["POST"])
def unsave(item_type=None, item_id=None):
	"""Remove a saved item from the session user's shelf. Idempotent hard delete."""
	_reject_guest()
	item_type, item_id = _normalize_item(item_type, item_id)

	user = frappe.session.user
	existing = frappe.db.exists(
		DOCTYPE, {"user": user, "item_type": item_type, "item_id": item_id}
	)
	if existing:
		frappe.delete_doc(DOCTYPE, existing, ignore_permissions=True, force=True)

	return {
		"saved": False,
		"item_type": item_type,
		"item_id": item_id,
	}


@frappe.whitelist(methods=["GET", "POST"])
def is_saved(item_type=None, item_id=None):
	"""Whether the session user has saved this item."""
	_reject_guest()
	item_type, item_id = _normalize_item(item_type, item_id)
	return {
		"is_saved": bool(
			frappe.db.exists(
				DOCTYPE,
				{
					"user": frappe.session.user,
					"item_type": item_type,
					"item_id": item_id,
				},
			)
		),
		"item_type": item_type,
		"item_id": item_id,
	}


@frappe.whitelist(methods=["GET", "POST"])
def list_saved(item_type=None, limit_start=0, limit=DEFAULT_LIMIT):
	"""
	List the session user's saved items (newest first), hydrated for cards.
	Missing/deleted targets are omitted.

	Named list_saved (not list) so the module does not shadow Python's builtin list().
	"""
	_reject_guest()
	user = frappe.session.user

	limit_start = max(cint(limit_start) or 0, 0)
	limit = min(max(cint(limit) or DEFAULT_LIMIT, 1), MAX_LIMIT)

	filters: Dict[str, Any] = {"user": user}
	type_filter = (item_type or "").strip().lower()
	if type_filter:
		if type_filter not in ITEM_TYPE_DOCTYPE:
			frappe.throw(_("item_type must be 'action' or 'event'"), frappe.ValidationError)
		filters["item_type"] = type_filter

	# Fetch a wider window so omitted deleted targets don't leave short pages empty.
	fetch_limit = min(limit * 3, MAX_LIMIT * 2)
	rows = frappe.get_all(
		DOCTYPE,
		filters=filters,
		fields=["name", "item_type", "item_id", "creation"],
		order_by="creation desc",
		start=limit_start,
		limit=fetch_limit,
	)

	action_ids = [r.item_id for r in rows if r.item_type == "action"]
	event_ids = [r.item_id for r in rows if r.item_type == "event"]
	actions = _hydrate_actions(action_ids)
	events = _hydrate_events(event_ids)

	items = []
	for row in rows:
		payload = actions.get(row.item_id) if row.item_type == "action" else events.get(row.item_id)
		if not payload:
			continue
		items.append(
			{
				"id": row.name,
				"item_type": row.item_type,
				"item_id": row.item_id,
				"saved_on": row.creation,
				"title": payload.get("title") or "",
				"image": payload.get("image"),
				"date_label": payload.get("date_label") or "",
				"city": payload.get("city") or "",
				"type": payload.get("type") or "",
				"category": payload.get("category") or "",
				"mode": payload.get("mode") or "",
				"author": payload.get("author") or {},
			}
		)
		if len(items) >= limit:
			break

	return {
		"items": items,
		"limit_start": limit_start,
		"limit": limit,
	}


def session_has_saved(item_type: str, item_id: str) -> bool:
	"""Helper for detail payloads: False for Guest / missing."""
	session_user = frappe.session.user
	if not session_user or session_user == "Guest" or not item_type or not item_id:
		return False
	item_type = item_type.strip().lower()
	if item_type not in ITEM_TYPE_DOCTYPE:
		return False
	return bool(
		frappe.db.exists(
			DOCTYPE,
			{
				"user": session_user,
				"item_type": item_type,
				"item_id": str(item_id).strip(),
			},
		)
	)
