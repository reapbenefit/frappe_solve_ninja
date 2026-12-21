# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""Owner-only skill review for one action. Does not change badges."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import now_datetime

from solve_ninja.api.marketplace_utils import reject_guest, skills_by_event_ids
from solve_ninja.solve_ninja.doctype.action_skill_review.action_skill_review import (
	_validate_suggestion,
)

DOCTYPE = "Action Skill Review"


def _owned_event(event_id: str):
	event_id = (event_id or "").strip()
	if not event_id:
		frappe.throw(_("event_id is required"), frappe.ValidationError)
	if not frappe.db.exists("Events", event_id):
		frappe.throw(_("Event not found"), frappe.DoesNotExistError)
	owner = frappe.db.get_value("Events", event_id, "user")
	if owner != frappe.session.user:
		frappe.throw(_("Not allowed"), frappe.PermissionError)
	return event_id, owner


def _resolve_badge(badge: str) -> str:
	badge = (badge or "").strip()
	if not badge:
		frappe.throw(_("badge is required"), frappe.ValidationError)
	if frappe.db.exists("Badge", badge):
		return badge
	name = frappe.db.get_value("Badge", {"title": badge}, "name")
	if name:
		return name
	frappe.throw(_("Badge not found"), frappe.ValidationError)


def _current_badges(event_id: str) -> list[str]:
	skills = skills_by_event_ids([event_id]).get(event_id) or []
	return [item["name"] for item in skills if item.get("name")]


def _empty_review(badge: str) -> dict:
	return {
		"badge": badge,
		"status": "Pending",
		"suggested_skill": "",
		"suggested_note": "",
		"suggestion_kind": "",
		"reviewed_on": "",
	}


def _review_payload(row) -> dict:
	reviewed_on = row.get("reviewed_on")
	return {
		"badge": row.get("badge") or "",
		"status": row.get("status") or "",
		"suggested_skill": row.get("suggested_skill") or "",
		"suggested_note": row.get("suggested_note") or "",
		"suggestion_kind": row.get("suggestion_kind") or "",
		"reviewed_on": str(reviewed_on) if reviewed_on else "",
	}


def _normalized_suggestion(badge, suggested_skill, suggested_note, suggestion_kind):
	suggested_skill = (suggested_skill or "").strip()
	suggested_note = (suggested_note or "").strip()
	suggestion_kind = (suggestion_kind or "").strip()
	if suggestion_kind == "blank":
		suggestion_kind = ""
	if suggested_skill:
		suggested_skill = _resolve_badge(suggested_skill)
	if not suggestion_kind and suggested_skill:
		suggestion_kind = "skill"
	elif not suggestion_kind and suggested_note:
		suggestion_kind = "other"
	_validate_suggestion(badge, suggested_skill, suggested_note, suggestion_kind)
	return suggested_skill, suggested_note, suggestion_kind


def _has_suggestion(row) -> bool:
	return bool(
		(row.get("suggested_skill") or "").strip()
		or (row.get("suggested_note") or "").strip()
		or (row.get("suggestion_kind") or "").strip()
	)


@frappe.whitelist(methods=["GET", "POST"])
def get_action_skill_reviews(event_id=None):
	"""Return the owner's review for each current skill on this action."""
	reject_guest()
	event_id, _owner = _owned_event(event_id)
	badges = _current_badges(event_id)
	rows = {}
	if badges:
		for row in frappe.get_all(
			DOCTYPE,
			filters={"event": event_id, "badge": ["in", badges]},
			fields=[
				"badge",
				"status",
				"suggested_skill",
				"suggested_note",
				"suggestion_kind",
				"reviewed_on",
			],
		):
			rows[row.badge] = row

	reviews = []
	for badge in badges:
		row = rows.get(badge)
		reviews.append(_review_payload(row) if row else _empty_review(badge))

	finished = all(item["status"] in ("Agreed", "Disagreed") for item in reviews)
	return {"event_id": event_id, "finished": finished, "reviews": reviews}


@frappe.whitelist(methods=["POST"])
def save_action_skill_review(
	event_id=None,
	badge=None,
	status=None,
	suggested_skill=None,
	suggested_note=None,
	suggestion_kind=None,
):
	"""Save one owner answer. A later No may add one suggestion. Answers do not change."""
	reject_guest()
	event_id, owner = _owned_event(event_id)
	badge = _resolve_badge(badge)
	if badge not in _current_badges(event_id):
		frappe.throw(_("Badge is not a current skill on this action"), frappe.ValidationError)

	status = (status or "").strip()
	if status not in ("Agreed", "Disagreed"):
		frappe.throw(_("status must be Agreed or Disagreed"), frappe.ValidationError)

	if status == "Agreed":
		kind_in = (suggestion_kind or "").strip()
		if (suggested_skill or "").strip() or (suggested_note or "").strip() or kind_in not in ("", "blank"):
			frappe.throw(_("An agreed review cannot include a suggestion"), frappe.ValidationError)
		skill, note, kind = "", "", ""
	else:
		skill, note, kind = _normalized_suggestion(badge, suggested_skill, suggested_note, suggestion_kind)

	existing_name = frappe.db.get_value(DOCTYPE, {"event": event_id, "badge": badge}, "name")
	if not existing_name:
		doc = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"event": event_id,
				"badge": badge,
				"user": owner,
				"status": status,
				"suggested_skill": skill,
				"suggested_note": note,
				"suggestion_kind": kind,
				"reviewed_on": now_datetime(),
			}
		)
		doc.insert(ignore_permissions=True)
		return _review_payload(doc.as_dict())

	doc = frappe.get_doc(DOCTYPE, existing_name)
	if doc.status == "Agreed" or _has_suggestion(doc):
		return _review_payload(doc.as_dict())

	if status != "Disagreed":
		frappe.throw(_("This answer cannot be changed"), frappe.ValidationError)
	if not skill and not note:
		return _review_payload(doc.as_dict())

	doc.suggested_skill = skill
	doc.suggested_note = note
	doc.suggestion_kind = kind
	doc.save(ignore_permissions=True)
	return _review_payload(doc.as_dict())
