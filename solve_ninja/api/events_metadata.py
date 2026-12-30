# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import json

import frappe
from frappe import _
from frappe.utils import cint

from solve_ninja.access import limit_visitors, may_act_for
from solve_ninja.api.marketplace_utils import public_file_url


# Fields the owner may change on the Events row (samaaja Events — no schema change).
EDITABLE_EVENT_FIELDS = (
	"title",
	"description",
	"attachment1",
	"attachment2",
	"date_of_action",
)

# Fields stored on Events Metadata (not on Events).
EDITABLE_METADATA_FIELDS = ("location",)

def _reject_guest():
	if not frappe.session.user or frappe.session.user == "Guest":
		frappe.throw(_("Login required"), frappe.PermissionError)


def _parse_fields(fields):
	if fields is None:
		return {}
	if isinstance(fields, str):
		fields = json.loads(fields)
	if not isinstance(fields, dict):
		frappe.throw(_("fields must be an object"), frappe.ValidationError)
	return fields


def _get_owned_event(event_name):
	"""Load Events and ensure session user owns it (Events.user)."""
	if not event_name:
		frappe.throw(_("Event is required"), frappe.ValidationError)

	if not frappe.db.exists("Events", event_name):
		frappe.throw(_("Event not found"), frappe.DoesNotExistError)

	doc = frappe.get_doc("Events", event_name)
	if doc.user != frappe.session.user:
		frappe.throw(_("Not allowed"), frappe.PermissionError)
	return doc


def get_metadata(event_name):
	"""Return Events Metadata row or None."""
	if not event_name:
		return None
	name = frappe.db.exists("Events Metadata", {"event": event_name})
	if not name:
		return None
	return frappe.get_doc("Events Metadata", name)


def get_or_create_metadata(event_name, user=None):
	"""Lazy-create Events Metadata for an event."""
	existing = get_metadata(event_name)
	if existing:
		return existing

	if not user:
		user = frappe.db.get_value("Events", event_name, "user")
	if not user:
		frappe.throw(_("Event has no owner"), frappe.ValidationError)

	doc = frappe.get_doc(
		{
			"doctype": "Events Metadata",
			"event": event_name,
			"user": user,
			"grid_pinned": 0,
			"grid_position": 0,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc


def get_metadata_map_for_events(event_ids):
	"""event_id -> {grid_pinned, location, grid_position, view_count} for a batch of events."""
	if not event_ids:
		return {}
	rows = frappe.get_all(
		"Events Metadata",
		filters={"event": ["in", list(event_ids)]},
		fields=["event", "grid_pinned", "location", "grid_position", "view_count", "modified"],
	)
	return {
		row.event: {
			"is_pinned": bool(cint(row.grid_pinned)),
			"location": row.location or "",
			"grid_position": cint(row.grid_position),
			"view_count": cint(row.view_count),
			"pinned_on": row.modified,
		}
		for row in rows
	}


def sum_action_view_counts_for_user(user_name: str) -> int:
	"""Recompute Project Views from Events Metadata (backfill / repair)."""
	if not user_name:
		return 0
	total = frappe.db.sql(
		"""
		SELECT COALESCE(SUM(COALESCE(m.view_count, 0)), 0)
		FROM `tabEvents Metadata` m
		INNER JOIN `tabEvents` e ON e.name = m.event
		WHERE e.user = %s
		""",
		(user_name,),
	)
	return cint(total[0][0]) if total else 0


def get_project_views_for_user(user_name: str) -> int:
	"""
	Marketplace Project Views for a user.

	Prefer denormalized Ninja Profile.project_views (same pattern as
	contributions / hours_invested). Fall back to SUM of action view_count.
	"""
	if not user_name:
		return 0
	if frappe.db.exists("Ninja Profile", user_name):
		# Column may be missing only before migrate; treat as 0 then.
		try:
			return cint(frappe.db.get_value("Ninja Profile", user_name, "project_views"))
		except Exception:
			pass
	return sum_action_view_counts_for_user(user_name)


def _increment_ninja_profile_project_views(user_name: str) -> None:
	"""Atomic +1 on Ninja Profile.project_views when an action view is counted."""
	if not user_name or not frappe.db.exists("Ninja Profile", user_name):
		return
	frappe.db.sql(
		"""
		UPDATE `tabNinja Profile`
		SET project_views = COALESCE(project_views, 0) + 1
		WHERE name = %s
		""",
		(user_name,),
	)


def _event_public_dict(event_row, meta=None):
	meta = meta or {}
	view_count = cint(meta.get("view_count"))
	return {
		"event_id": event_row.name,
		"title": event_row.title or "",
		"description": event_row.description or "",
		"type": event_row.type or "",
		"category": event_row.category or "",
		"date_of_action": event_row.date_of_action,
		"attachment1": public_file_url(event_row.attachment1),
		"attachment2": public_file_url(event_row.attachment2),
		"hours_invested": event_row.hours_invested,
		"location": meta.get("location") or "",
		"grid_position": meta.get("grid_position", 0),
		"is_pinned": True,
		"pinned_on": meta.get("pinned_on"),
		"views": view_count,
		"view_count": view_count,
	}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def record_action_view(event=None, event_id=None):
	"""
	Increment view_count when an action detail is opened (any entry path).

	Guest OK. Owner opening their own action does not increment (V1).
	No refresh dedupe in V1 — atomic increment only.
	"""
	limit_visitors("action_view", limit=1000)
	event_name = (event or event_id or "").strip()
	if not event_name:
		frappe.throw(_("event is required"), frappe.ValidationError)

	owner = frappe.db.get_value("Events", event_name, "user")
	if not owner:
		frappe.throw(_("Event not found"), frappe.DoesNotExistError)

	session_user = frappe.session.user if frappe.session.user else "Guest"
	# Owner self-views do not count toward Project Views.
	if session_user not in (None, "", "Guest") and session_user == owner:
		meta = get_or_create_metadata(event_name, user=owner)
		count = cint(meta.view_count)
		return {
			"event_id": event_name,
			"views": count,
			"view_count": count,
			"counted": False,
		}

	get_or_create_metadata(event_name, user=owner)
	frappe.db.sql(
		"""
		UPDATE `tabEvents Metadata`
		SET view_count = COALESCE(view_count, 0) + 1
		WHERE event = %s
		""",
		(event_name,),
	)
	_increment_ninja_profile_project_views(owner)
	frappe.db.commit()
	count = cint(frappe.db.get_value("Events Metadata", {"event": event_name}, "view_count"))
	return {
		"event_id": event_name,
		"views": count,
		"view_count": count,
		"counted": True,
	}


@frappe.whitelist(methods=["POST"])
def update_event(event, fields=None):
	"""
	Owner-only basic edit of an Events row (+ optional Events Metadata.location).
	Does not re-run CMP extract metadata.
	"""
	_reject_guest()
	fields = _parse_fields(fields)
	doc = _get_owned_event(event)

	changed = False
	for key in EDITABLE_EVENT_FIELDS:
		if key not in fields:
			continue
		value = fields.get(key)
		# Allow clearing attachments with empty string / None.
		if key in ("attachment1", "attachment2") and value in (None,):
			value = ""
		setattr(doc, key, value)
		changed = True

	meta_changed = False
	meta = None
	if any(k in fields for k in EDITABLE_METADATA_FIELDS):
		meta = get_or_create_metadata(doc.name, user=doc.user)
		if "location" in fields:
			meta.location = fields.get("location") or ""
			meta_changed = True

	if not changed and not meta_changed:
		frappe.throw(_("No editable fields provided"), frappe.ValidationError)

	if changed:
		doc.flags.ignore_permissions = True
		# Partial owner edits should not fail if legacy rows miss optional masters.
		doc.flags.ignore_mandatory = True
		doc.save()

	if meta_changed and meta:
		meta.flags.ignore_permissions = True
		meta.save()

	meta = meta or get_metadata(doc.name)
	result = doc.as_dict()
	result["location"] = (meta.location if meta else "") or ""
	result["is_pinned"] = bool(cint(meta.grid_pinned)) if meta else False
	return result


@frappe.whitelist(methods=["POST"])
def pin_event(event):
	"""Pin an owned event to the profile grid. Idempotent."""
	_reject_guest()
	doc = _get_owned_event(event)
	meta = get_or_create_metadata(doc.name, user=doc.user)
	if not cint(meta.grid_pinned):
		meta.grid_pinned = 1
		meta.flags.ignore_permissions = True
		meta.save()
	return {"pinned": True, "event": doc.name}


@frappe.whitelist(methods=["POST"])
def unpin_event(event):
	"""Unpin an owned event from the profile grid. Idempotent."""
	_reject_guest()
	doc = _get_owned_event(event)
	meta = get_metadata(doc.name)
	if meta and cint(meta.grid_pinned):
		meta.grid_pinned = 0
		meta.flags.ignore_permissions = True
		meta.save()
	return {"pinned": False, "event": doc.name}


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def get_public_pins(username=None, user=None, limit_start=0, limit=20):
	"""
	Public list of grid-pinned events for a username. Only the member or a service may use the user ID.
	Guest-allowed. Never returns email/phone.
	"""
	identifier = (username or user or "").strip()
	if not identifier:
		frappe.throw(_("username is required"), frappe.ValidationError)

	user_name = frappe.db.get_value("User", {"username": identifier}, "name")
	# A user ID contains the phone number, so others may not use it to find out who has that number.
	if not user_name and may_act_for(identifier) and frappe.db.exists("User", identifier):
		user_name = identifier

	if not user_name or user_name in ("Administrator", "Guest"):
		frappe.throw(_("User not found"), frappe.DoesNotExistError)
	# The user ID contains the phone number, so only the username is returned.
	public_name = frappe.db.get_value("User", user_name, "username") or ""

	limit_start = cint(limit_start) or 0
	limit = min(cint(limit) or 20, 50)

	pinned = frappe.get_all(
		"Events Metadata",
		filters={"user": user_name, "grid_pinned": 1},
		fields=["event", "location", "grid_position", "view_count", "modified"],
		order_by="grid_position asc, modified desc",
		start=limit_start,
		limit=limit,
	)
	if not pinned:
		return {"pins": [], "user": public_name}

	event_ids = [row.event for row in pinned]
	events = {
		e.name: e
		for e in frappe.get_all(
			"Events",
			filters={"name": ["in", event_ids], "user": user_name},
			fields=[
				"name",
				"title",
				"description",
				"type",
				"category",
				"date_of_action",
				"attachment1",
				"attachment2",
				"hours_invested",
			],
		)
	}

	meta_by_event = {
		row.event: {
			"location": row.location or "",
			"grid_position": cint(row.grid_position),
			"view_count": cint(row.view_count),
			"pinned_on": row.modified,
		}
		for row in pinned
	}

	pins = []
	for row in pinned:
		event_row = events.get(row.event)
		if not event_row:
			continue
		pins.append(_event_public_dict(event_row, meta_by_event.get(row.event)))

	return {"pins": pins, "user": public_name}
