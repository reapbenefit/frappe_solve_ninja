# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""
Session-user profile self-edit APIs.

Additive only — does not change mobile update_user, User.headline auto-updates,
Follow, Events Metadata, or Ninja Profile metrics.
"""

import json

import frappe
from frappe import _
from frappe.utils import getdate

from solve_ninja.api.common import assign_city


# User fields the owner may change via update_my_profile.
EDITABLE_USER_FIELDS = (
	"first_name",
	"last_name",
	"user_image",
	"banner_image",
	"bio",
)

# User Metadata fields (tagline is custom; city/state already on DocType).
EDITABLE_METADATA_FIELDS = (
	"tagline",
	"city",
	"state",
)

EXPERIENCE_FIELDS = ("institution", "role", "from_date", "to_date")
EDUCATION_FIELDS = ("institution", "field_of_study", "from_date", "to_date")
INTEREST_FIELDS = ("interest",)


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


def _session_user_name():
	_reject_guest()
	user = frappe.session.user
	if user in ("Administrator",):
		# Allow Administrator in tests/desk; website Guest already rejected.
		pass
	if not frappe.db.exists("User", user):
		frappe.throw(_("User not found"), frappe.DoesNotExistError)
	return user


def get_or_create_user_metadata(user_name):
	"""Lazy-create User Metadata for the given user (name = user email)."""
	if frappe.db.exists("User Metadata", user_name):
		return frappe.get_doc("User Metadata", user_name)

	doc = frappe.get_doc({"doctype": "User Metadata", "user": user_name})
	doc.insert(ignore_permissions=True)
	return doc


def _resolve_city(city_value):
	"""
	Resolve city the same way as mobile update_user (assign_city).
	Accepts existing Samaaja Cities name or free-text city name.
	"""
	if city_value is None:
		return None
	city_value = str(city_value).strip()
	if not city_value:
		return ""
	# Prefer exact DocType name match; otherwise create/resolve via assign_city.
	if frappe.db.exists("Samaaja Cities", city_value):
		return city_value
	return assign_city(None, city_value) or ""


def _resolve_state(state_value):
	if state_value is None:
		return None
	state_value = str(state_value).strip()
	if not state_value:
		return ""
	if not frappe.db.exists("Samaaja States", state_value):
		frappe.throw(_("Invalid state"), frappe.ValidationError)
	return state_value


def _public_file_url(path):
	if not path:
		return None
	if str(path).startswith("http://") or str(path).startswith("https://"):
		return path
	return f"{frappe.utils.get_url()}{path}"


def _row_dict(row, fields):
	out = {"name": row.name}
	for key in fields:
		out[key] = row.get(key)
	return out


def serialize_portfolio(meta):
	"""Return tagline + child tables for profile payload."""
	if not meta:
		return {
			"tagline": "",
			"experience": [],
			"education": [],
			"interests": [],
			"city": None,
			"state": None,
		}

	return {
		"tagline": getattr(meta, "tagline", None) or "",
		"city": meta.city or None,
		"state": meta.state or None,
		"experience": [
			_row_dict(row, EXPERIENCE_FIELDS) for row in (meta.get("experience") or [])
		],
		"education": [
			_row_dict(row, EDUCATION_FIELDS) for row in (meta.get("education") or [])
		],
		"interests": [
			_row_dict(row, INTEREST_FIELDS) for row in (meta.get("interests") or [])
		],
	}


def _profile_snapshot(user_name):
	user = frappe.get_doc("User", user_name)
	meta = (
		frappe.get_doc("User Metadata", user_name)
		if frappe.db.exists("User Metadata", user_name)
		else None
	)
	portfolio = serialize_portfolio(meta)
	return {
		"user": user_name,
		"first_name": user.first_name or "",
		"last_name": user.last_name or "",
		"full_name": user.full_name or "",
		"user_image": _public_file_url(user.user_image),
		"banner_image": _public_file_url(user.banner_image),
		"bio": user.bio or "",
		"tagline": portfolio["tagline"],
		"city": portfolio["city"],
		"state": portfolio["state"],
		"experience": portfolio["experience"],
		"education": portfolio["education"],
		"interests": portfolio["interests"],
	}


def _find_child_row(meta, table_field, row_name):
	for row in meta.get(table_field) or []:
		if row.name == row_name:
			return row
	return None


def _parse_optional_date(value):
	if value in (None, ""):
		return None
	return getdate(value)


@frappe.whitelist(methods=["POST"])
def update_my_profile(fields=None):
	"""
	Owner-only update of allowlisted User + User Metadata profile fields.
	Does not touch User.headline (auto category headline).
	"""
	user_name = _session_user_name()
	fields = _parse_fields(fields)

	user_changed = any(k in fields for k in EDITABLE_USER_FIELDS)
	meta_changed = any(k in fields for k in EDITABLE_METADATA_FIELDS)
	if not user_changed and not meta_changed:
		frappe.throw(_("No editable fields provided"), frappe.ValidationError)

	if user_changed:
		user = frappe.get_doc("User", user_name)
		for key in EDITABLE_USER_FIELDS:
			if key not in fields:
				continue
			value = fields.get(key)
			if key in ("user_image", "banner_image") and value is None:
				value = ""
			setattr(user, key, value)

		# Keep full_name in sync when name pieces change.
		if "first_name" in fields or "last_name" in fields:
			first = user.first_name or ""
			middle = user.middle_name or ""
			last = user.last_name or ""
			user.full_name = " ".join(filter(None, [first, middle, last]))

		user.flags.ignore_permissions = True
		user.flags.ignore_password_policy = True
		user.save()

		# Sync metadata full_name when name changes and metadata already exists.
		if ("first_name" in fields or "last_name" in fields) and frappe.db.exists(
			"User Metadata", user_name
		):
			frappe.db.set_value(
				"User Metadata", user_name, "full_name", user.full_name, update_modified=False
			)

	if meta_changed:
		meta = get_or_create_user_metadata(user_name)
		if "tagline" in fields:
			meta.tagline = fields.get("tagline") or ""
		if "city" in fields:
			resolved = _resolve_city(fields.get("city"))
			if resolved is not None:
				meta.city = resolved or None
				# Mirror onto User.city when that custom field exists (mobile path).
				if frappe.get_meta("User").has_field("city"):
					frappe.db.set_value(
						"User", user_name, "city", meta.city, update_modified=False
					)
		if "state" in fields:
			resolved_state = _resolve_state(fields.get("state"))
			if resolved_state is not None:
				meta.state = resolved_state or None
		meta.flags.ignore_permissions = True
		meta.save()

	return _profile_snapshot(user_name)


@frappe.whitelist(methods=["POST"])
def add_experience(fields=None):
	"""Add a work experience row for the session user."""
	user_name = _session_user_name()
	fields = _parse_fields(fields)
	institution = (fields.get("institution") or "").strip()
	role = (fields.get("role") or "").strip()
	if not institution or not role:
		frappe.throw(_("institution and role are required"), frappe.ValidationError)

	meta = get_or_create_user_metadata(user_name)
	row = meta.append(
		"experience",
		{
			"institution": institution,
			"role": role,
			"from_date": _parse_optional_date(fields.get("from_date")),
			"to_date": _parse_optional_date(fields.get("to_date")),
		},
	)
	meta.flags.ignore_permissions = True
	meta.save()
	return _row_dict(row, EXPERIENCE_FIELDS)


@frappe.whitelist(methods=["POST"])
def update_experience(row_name, fields=None):
	"""Update an owned experience child row by name."""
	user_name = _session_user_name()
	fields = _parse_fields(fields)
	if not row_name:
		frappe.throw(_("row_name is required"), frappe.ValidationError)

	meta = get_or_create_user_metadata(user_name)
	row = _find_child_row(meta, "experience", row_name)
	if not row:
		frappe.throw(_("Experience row not found"), frappe.DoesNotExistError)

	for key in EXPERIENCE_FIELDS:
		if key not in fields:
			continue
		if key in ("from_date", "to_date"):
			setattr(row, key, _parse_optional_date(fields.get(key)))
		else:
			value = fields.get(key)
			if key in ("institution", "role"):
				value = (value or "").strip()
				if not value:
					frappe.throw(_("{0} is required").format(key), frappe.ValidationError)
			setattr(row, key, value)

	meta.flags.ignore_permissions = True
	meta.save()
	return _row_dict(row, EXPERIENCE_FIELDS)


@frappe.whitelist(methods=["POST"])
def delete_experience(row_name):
	"""Delete an owned experience child row by name."""
	user_name = _session_user_name()
	if not row_name:
		frappe.throw(_("row_name is required"), frappe.ValidationError)

	meta = get_or_create_user_metadata(user_name)
	row = _find_child_row(meta, "experience", row_name)
	if not row:
		frappe.throw(_("Experience row not found"), frappe.DoesNotExistError)

	meta.remove(row)
	meta.flags.ignore_permissions = True
	meta.save()
	return {"deleted": True, "row_name": row_name}


@frappe.whitelist(methods=["POST"])
def add_education(fields=None):
	"""Add an education row for the session user."""
	user_name = _session_user_name()
	fields = _parse_fields(fields)
	institution = (fields.get("institution") or "").strip()
	if not institution:
		frappe.throw(_("institution is required"), frappe.ValidationError)

	meta = get_or_create_user_metadata(user_name)
	row = meta.append(
		"education",
		{
			"institution": institution,
			"field_of_study": (fields.get("field_of_study") or "").strip() or None,
			"from_date": _parse_optional_date(fields.get("from_date")),
			"to_date": _parse_optional_date(fields.get("to_date")),
		},
	)
	meta.flags.ignore_permissions = True
	meta.save()
	return _row_dict(row, EDUCATION_FIELDS)


@frappe.whitelist(methods=["POST"])
def update_education(row_name, fields=None):
	"""Update an owned education child row by name."""
	user_name = _session_user_name()
	fields = _parse_fields(fields)
	if not row_name:
		frappe.throw(_("row_name is required"), frappe.ValidationError)

	meta = get_or_create_user_metadata(user_name)
	row = _find_child_row(meta, "education", row_name)
	if not row:
		frappe.throw(_("Education row not found"), frappe.DoesNotExistError)

	for key in EDUCATION_FIELDS:
		if key not in fields:
			continue
		if key in ("from_date", "to_date"):
			setattr(row, key, _parse_optional_date(fields.get(key)))
		elif key == "institution":
			value = (fields.get(key) or "").strip()
			if not value:
				frappe.throw(_("institution is required"), frappe.ValidationError)
			setattr(row, key, value)
		else:
			setattr(row, key, (fields.get(key) or "").strip() or None)

	meta.flags.ignore_permissions = True
	meta.save()
	return _row_dict(row, EDUCATION_FIELDS)


@frappe.whitelist(methods=["POST"])
def delete_education(row_name):
	"""Delete an owned education child row by name."""
	user_name = _session_user_name()
	if not row_name:
		frappe.throw(_("row_name is required"), frappe.ValidationError)

	meta = get_or_create_user_metadata(user_name)
	row = _find_child_row(meta, "education", row_name)
	if not row:
		frappe.throw(_("Education row not found"), frappe.DoesNotExistError)

	meta.remove(row)
	meta.flags.ignore_permissions = True
	meta.save()
	return {"deleted": True, "row_name": row_name}


@frappe.whitelist(methods=["POST"])
def add_interest(fields=None):
	"""Add a free-text interest for the session user."""
	user_name = _session_user_name()
	fields = _parse_fields(fields)
	interest = (fields.get("interest") or "").strip()
	if not interest:
		frappe.throw(_("interest is required"), frappe.ValidationError)

	meta = get_or_create_user_metadata(user_name)
	row = meta.append("interests", {"interest": interest})
	meta.flags.ignore_permissions = True
	meta.save()
	return _row_dict(row, INTEREST_FIELDS)


@frappe.whitelist(methods=["POST"])
def update_interest(row_name, fields=None):
	"""Update an owned interest child row by name."""
	user_name = _session_user_name()
	fields = _parse_fields(fields)
	if not row_name:
		frappe.throw(_("row_name is required"), frappe.ValidationError)

	meta = get_or_create_user_metadata(user_name)
	row = _find_child_row(meta, "interests", row_name)
	if not row:
		frappe.throw(_("Interest row not found"), frappe.DoesNotExistError)

	if "interest" in fields:
		interest = (fields.get("interest") or "").strip()
		if not interest:
			frappe.throw(_("interest is required"), frappe.ValidationError)
		row.interest = interest

	meta.flags.ignore_permissions = True
	meta.save()
	return _row_dict(row, INTEREST_FIELDS)


@frappe.whitelist(methods=["POST"])
def delete_interest(row_name):
	"""Delete an owned interest child row by name."""
	user_name = _session_user_name()
	if not row_name:
		frappe.throw(_("row_name is required"), frappe.ValidationError)

	meta = get_or_create_user_metadata(user_name)
	row = _find_child_row(meta, "interests", row_name)
	if not row:
		frappe.throw(_("Interest row not found"), frappe.DoesNotExistError)

	meta.remove(row)
	meta.flags.ignore_permissions = True
	meta.save()
	return {"deleted": True, "row_name": row_name}
