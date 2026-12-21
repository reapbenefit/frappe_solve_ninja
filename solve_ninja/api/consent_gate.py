# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import cint


def is_consent_enforcement_enabled() -> bool:
	"""Return True when Solve Ninja Settings.require_consent_before_actions is enabled."""
	try:
		settings = frappe.get_cached_doc("Solve Ninja Settings")
		return bool(cint(settings.get("require_consent_before_actions")))
	except Exception:
		return False


def _get_user_consent_status_safe(user: str) -> dict:
	"""Call Track A consent status API when available."""
	from solve_ninja.api.consent import get_user_consent_status

	return get_user_consent_status(user=user) or {}


def _resolve_target_user(user: str | None) -> str:
	target_user = (user or frappe.session.user or "").strip()
	if not target_user or target_user == "Guest":
		frappe.throw(_("Authentication required to check consent status."), frappe.PermissionError)

	if user and target_user != frappe.session.user and "System Manager" not in frappe.get_roles():
		frappe.throw(_("Not permitted to check consent status for another user."), frappe.PermissionError)

	return target_user


@frappe.whitelist(allow_guest=True)
def get_consent_enforcement_status() -> dict:
	"""Tell the signup page whether consent is enforced. Safe for guests: returns only the flag."""
	return {"enforcement_enabled": is_consent_enforcement_enabled()}


@frappe.whitelist()
def check_user_consent_gate(user: str | None = None) -> dict:
	"""Check whether consent enforcement blocks or allows the user."""
	if not is_consent_enforcement_enabled():
		return {
			"enforcement_enabled": False,
			"requires_consent": False,
			"is_consent_complete": True,
		}

	target_user = _resolve_target_user(user)

	if not frappe.db.exists("DocType", "User Consent"):
		return {
			"enforcement_enabled": True,
			"requires_consent": False,
			"is_consent_complete": True,
			"user": target_user,
		}

	try:
		status = _get_user_consent_status_safe(target_user)
	except ImportError:
		return {
			"enforcement_enabled": True,
			"requires_consent": False,
			"is_consent_complete": True,
			"user": target_user,
		}

	is_complete = bool(status.get("is_consent_complete"))
	result = {
		"enforcement_enabled": True,
		"requires_consent": not is_complete,
		"is_consent_complete": is_complete,
		"user": target_user,
		"age_band": status.get("age_band"),
		"missing_consent_types": status.get("missing_consent_types") or [],
		"accepted_documents": status.get("accepted_documents") or [],
	}

	try:
		if frappe.session.user != "Guest":
			result["csrf_token"] = frappe.sessions.get_csrf_token()
	except Exception:
		pass

	return result


def assert_consent_complete(user: str | None = None) -> bool:
	"""Raise PermissionError when enforcement is enabled and user consent is incomplete."""
	if not is_consent_enforcement_enabled():
		return True

	gate = check_user_consent_gate(user=user)
	if gate.get("requires_consent"):
		frappe.throw(
			_("Please complete required user consent before continuing."),
			frappe.PermissionError,
		)

	return True
