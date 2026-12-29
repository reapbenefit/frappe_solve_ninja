# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""The profile the website shows, built from Frappe's own data in the shape CMP returns."""

from collections import defaultdict

import frappe

from solve_ninja.access import hide_contacts, public_name
from solve_ninja.api.events_metadata import get_metadata_map_for_events

# Import accounts own hundreds of thousands of actions: loading them would block the site.
ACTIONS_MAX = 2000


def build_profile(user_name, hide=True):
	"""Profile, actions and skills of one person. `hide` removes contact details from their texts."""
	text = hide_contacts if hide else (lambda value: value)
	user = frappe.db.get_value(
		"User", user_name, ["first_name", "last_name", "username", "bio", "user_image", "location"], as_dict=True
	)
	metadata = (
		frappe.db.get_value("User Metadata", user_name, ["summary", "city", "state", "partner"], as_dict=True)
		or frappe._dict()
	)
	reviews = _reviews(user_name)
	actions = _actions(user_name)
	skills_by_action = _skills_by_action(user_name) if actions else {}
	pins = get_metadata_map_for_events([action.name for action in actions])

	return {
		"first_name": public_name(user.first_name) if hide else user.first_name,
		"last_name": text(user.last_name),
		"username": user.username,
		"is_verified": bool(reviews),
		"bio": text(user.bio),
		"image": _full_url(user.user_image),
		"location_state": metadata.state,
		"location_city": metadata.city,
		"location_country": text(user.location),
		"highlight": text(metadata.summary or _highlighted_action_text(user_name)),
		"communities": [],
		"actions": [
			{
				"uuid": action.name,
				"title": text(action.title),
				"hours_invested": action.hours_invested,
				"description": text(action.description),
				"status": None,
				"is_verified": bool(action.verified_by),
				"is_pinned": bool((pins.get(action.name) or {}).get("is_pinned")),
				"category": action.category,
				"type": action.type,
				"created_at": str(action.creation),
				"date_of_action": str(action.date_of_action) if action.date_of_action else None,
				"attachment1": action.attachment1,
				"attachment2": action.attachment2,
				"skills": [
					{**skill, "relevance": text(skill["relevance"])} for skill in skills_by_action.get(action.name, [])
				],
			}
			for action in actions
		],
		"skills": _skill_totals(actions, skills_by_action, text),
		"expert_reviews": [{field: text(value) for field, value in review.items()} for review in reviews],
		"partner": _partner(metadata.partner),
	}


def _highlighted_action_text(user_name):
	"""Shown until the person has an AI summary."""
	return frappe.db.get_value("Events", {"user": user_name, "highlight": 1}, "description")


def _full_url(path):
	if not path or path.startswith("http"):
		return path or None
	return frappe.utils.get_url(path)


def _actions(user_name):
	if frappe.db.count("Events", {"user": user_name}) > ACTIONS_MAX:
		return []
	return frappe.db.sql(
		"""
		SELECT name, title, hours_invested, description, verified_by, category, type, creation, date_of_action,
			attachment1, attachment2
		FROM `tabEvents`
		WHERE `user` = %s
		ORDER BY (date_of_action IS NULL), date_of_action DESC, creation DESC
		""",
		(user_name,),
		as_dict=True,
	)


def _skills_by_action(user_name):
	"""Action -> its skills. Badges without the "skill" tag are left out.

	Some skills were saved twice for one action, once without a reason: they count once, with the reason.
	"""
	is_skill = {
		badge.name
		for badge in frappe.get_all("Badge", fields=["name", "_user_tags"])
		if "skill" in (badge._user_tags or "").split(",")
	}
	rows = frappe.db.sql(
		"""
		SELECT log.reference_name, log.badge, log.reason, micro.title, micro.level, micro.description
		FROM `tabEnergy Point Log` log
		LEFT JOIN `tabMicroskill` micro ON micro.name = log.microskill
		WHERE log.`user` = %s AND log.reference_doctype = 'Events' AND log.type = 'Auto' AND log.reverted = 0
		ORDER BY log.creation, log.name
		""",
		(user_name,),
		as_dict=True,
	)
	skills = defaultdict(dict)
	for row in rows:
		saved = skills[row.reference_name].get(row.badge)
		if row.badge not in is_skill or (saved and (saved["relevance"] or not row.reason)):
			continue
		skills[row.reference_name][row.badge] = {
			"name": row.badge.lower().replace(" ", "_"),
			"label": row.badge,
			"relevance": row.reason or None,
			"response": None,
			"microskill": {"title": row.title, "level": row.level, "description": row.description} if row.title else None,
		}
	return {action: list(by_badge.values()) for action, by_badge in skills.items()}


def _skill_totals(actions, skills_by_action, text):
	"""Each skill once, with the actions that show it. Most used first."""
	totals = {}
	for action in actions:
		for skill in skills_by_action.get(action.name, []):
			total = totals.setdefault(
				skill["label"], {"name": skill["name"], "label": skill["label"], "history": []}
			)
			total["history"].append({"action_title": text(action.title), "summary": text(skill["relevance"])})
	ordered = sorted(totals.values(), key=lambda skill: (-len(skill["history"]), skill["label"]))
	# The website uses the id only to tell the skills of one profile apart.
	return [{"id": index, **skill} for index, skill in enumerate(ordered, start=1)]


def _reviews(user_name):
	fields = ["review_title", "reviewer_name", "designation", "comment", "organisation"]
	# Older reviews keep the job title in a misspelled column that is no longer in the form.
	old_column = ["desigantion"] if frappe.db.has_column("User Review", "desigantion") else []
	reviews = frappe.get_all(
		"User Review", {"user": user_name, "status": "Accepted"}, fields + old_column, order_by="creation desc"
	)
	for review in reviews:
		review.designation = review.designation or review.get("desigantion")
	return [{field: review.get(field) or "Not Available" for field in fields} for review in reviews]


def _partner(name):
	partner = frappe.db.get_value("Partner", name, ["partner_name", "partner_logo"], as_dict=True) if name else None
	if not partner:
		return None
	return {"partner_name": partner.partner_name or "", "partner_logo": partner.partner_logo or ""}
