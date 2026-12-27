# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""
Core Consent Capture APIs (v1) for Solve Ninja (`web_app` and `whatsapp_bot` / Glific).

Provisional Auth Note (Task 0.3):
    All three endpoints currently allow guest calls (`allow_guest=True`) for parity with
    existing Glific / pre-login web signup endpoints (`add_user`, `chatbot_single_message_action`),
    pending final security review before D3 production deployment (see `dev.md` Decision Log).

Glific (`whatsapp_bot`) Flow Wiring Contract:
    1. Fetch current legal documents (optional if copy is stored in Glific flow):
       GET /api/method/solve_ninja.api.consent.get_active_consent_documents

    2. Check whether a returning/existing user already has complete active consent:
       GET /api/method/solve_ninja.api.consent.get_user_consent_status?mobile=919876543210

    3. Adult (`18_plus`) single-call capture:
       POST /api/method/solve_ninja.api.consent.capture_user_consent
       Request JSON:
       {
           "mobile": "919876543210",
           "consent_type": "adult_self",
           "document_type": "Adult",
           "channel": "whatsapp_bot",
           "age_band": "18_plus"
       }
       Response JSON (`message`):
       {
           "user_consent": "UC-2026-000001",
           "consent_session_id": null,
           "is_consent_complete": true,
           "consent_already_completed": false
       }

    4. Minor (`under_18`) two-step capture (Guardian first, then Student):
       Step A (Guardian):
       POST /api/method/solve_ninja.api.consent.capture_user_consent
       Request JSON:
       {
           "mobile": "919876543210",
           "consent_type": "guardian",
           "document_type": "Guardian",
           "channel": "whatsapp_bot",
           "age_band": "under_18",
           "guardian_name": "Anita Sharma",
           "guardian_relationship": "Mother"
       }
       Response JSON (`message`):
       {
           "user_consent": "UC-2026-000002",
           "consent_session_id": "550e8400-e29b-41d4-a716-446655440000",
           "is_consent_complete": false,
           "consent_already_completed": false
       }

       Step B (Student — use the same mobile; no session ID is required):
       POST /api/method/solve_ninja.api.consent.capture_user_consent
       Request JSON:
       {
           "mobile": "919876543210",
           "consent_type": "student_self",
           "document_type": "Student",
           "channel": "whatsapp_bot",
           "age_band": "under_18"
       }
       Response JSON (`message`):
       {
           "user_consent": "UC-2026-000003",
           "consent_session_id": "550e8400-e29b-41d4-a716-446655440000",
           "is_consent_complete": true,
           "consent_already_completed": false
       }
"""

import json
from types import SimpleNamespace
import uuid

import frappe
from frappe import _
from frappe.utils import get_datetime, now_datetime

from solve_ninja.access import has_whatsapp_secret, is_service, may_act_for
from solve_ninja.utils import log_integration_request, validate_and_normalize_mobile

SERVICE_NAME = "User Consent API"

VALID_CHANNELS = ("whatsapp_bot", "web_app")
VALID_AGE_BANDS = ("18_plus", "under_18")
DOCUMENT_TYPES = ("Adult", "Guardian", "Student")

CONSENT_TYPE_TO_DOCUMENT_TYPE = {
	"adult_self": "Adult",
	"guardian": "Guardian",
	"student_self": "Student",
}

AGE_BAND_REQUIRED_CONSENT_TYPES = {
	"18_plus": ("adult_self",),
	"under_18": ("guardian", "student_self"),
}

_CAPTURE_PARAM_KEYS = (
	"user",
	"mobile",
	"consent_type",
	"document",
	"document_type",
	"channel",
	"age_band",
	"consented_at",
	"consent_session_id",
	"guardian_name",
	"guardian_relationship",
	"ip_address",
	"user_agent",
)


def _get_bound_request():
	"""Return the active HTTP request object, or None when called outside a request."""
	try:
		req = getattr(frappe, "request", None)
		if req is None:
			return None
		# Force LocalProxy resolution to confirm an HTTP request is bound
		_ = req.method
		return req
	except RuntimeError:
		return None


def _extract_request_params(explicit_kwargs):
	"""Merge HTTP JSON/form params with explicit Python keyword arguments."""
	merged = {}

	req = _get_bound_request()
	raw_data = getattr(req, "data", None) if req else None
	if raw_data:
		try:
			parsed = json.loads(raw_data)
			if isinstance(parsed, dict):
				merged.update(parsed)
		except (TypeError, ValueError):
			pass

	form_dict = getattr(frappe.local, "form_dict", None)
	if isinstance(form_dict, dict):
		for key in _CAPTURE_PARAM_KEYS:
			if key in form_dict and key not in merged and form_dict.get(key) is not None:
				merged[key] = form_dict.get(key)

	for key, value in explicit_kwargs.items():
		if value is not None:
			merged[key] = value

	return merged


def _resolve_user(user=None, mobile=None, allow_session_fallback=True):
	"""Resolve a Frappe User name from explicit `user`, `mobile`, or authenticated session."""
	user_val = (user or "").strip() if isinstance(user, str) else user
	mobile_val = str(mobile).strip() if mobile is not None else ""

	if user_val:
		if not frappe.db.exists("User", user_val):
			frappe.throw(_("User {0} not found.").format(user_val))
		return user_val

	if mobile_val:
		cleaned = mobile_val.lstrip("+").replace(" ", "").replace("-", "")
		normalized = validate_and_normalize_mobile(cleaned)
		mobile_variants = [normalized]
		if normalized.startswith("91"):
			mobile_variants.append(normalized[2:])
		user_names = frappe.db.get_all(
			"User", filters={"mobile_no": ["in", mobile_variants]}, pluck="name"
		)
		if not user_names:
			frappe.throw(_("No user found for mobile number {0}.").format(mobile_val))
		if len(user_names) > 1:
			frappe.throw(
				_(
					"Multiple users use mobile number {0}. Provide the specific user identifier "
					"to identify the child whose consent is being recorded."
				).format(mobile_val)
			)
		return user_names[0]

	if allow_session_fallback:
		session_user = getattr(frappe.session, "user", None)
		if session_user and session_user != "Guest" and frappe.db.exists("User", session_user):
			return session_user

	frappe.throw(_("Either user or mobile is required."))


def _require_consent_access(user, channel=None):
	"""
	Consent belongs to a person, often a child: never trust a phone number on its own.

	On the web only the logged-in person may read or give their consent. WhatsApp must send the
	secret (see solve_ninja.access). Unlike other WhatsApp functions this stays closed until
	`whatsapp_secret` is configured. System Managers are always allowed.
	"""
	if is_service():
		return
	if channel != "whatsapp_bot" and may_act_for(user):
		return
	if channel != "web_app" and has_whatsapp_secret():
		return
	frappe.throw(_("Not permitted"), frappe.PermissionError)


def _get_active_documents_map():
	"""Return dict keyed by `document_type` for currently active Consent Documents."""
	if not frappe.db.exists("DocType", "Consent Document"):
		return {}

	rows = frappe.get_all(
		"Consent Document",
		filters={"is_active": 1, "document_type": ["in", list(DOCUMENT_TYPES)]},
		fields=[
			"name",
			"document_type",
			"version",
			"title",
			"effective_from",
			"content",
			"file",
			"language",
		],
		order_by="effective_from desc, modified desc",
		ignore_permissions=True,
	)

	active_map = {}
	for row in rows:
		if row.document_type not in active_map:
			active_map[row.document_type] = row
	return active_map


def _resolve_active_consent_document(consent_type, document=None, document_type=None):
	"""Resolve and validate the active Consent Document matching `consent_type`."""
	expected_doc_type = CONSENT_TYPE_TO_DOCUMENT_TYPE.get(consent_type)
	if not expected_doc_type:
		frappe.throw(_("Invalid consent_type: {0}. Must be one of {1}.").format(
			consent_type, ", ".join(CONSENT_TYPE_TO_DOCUMENT_TYPE.keys())
		))

	if document_type and document_type != expected_doc_type:
		frappe.throw(
			_("document_type {0} does not match consent_type {1} (expected {2}).").format(
				document_type, consent_type, expected_doc_type
			)
		)

	if document:
		doc = frappe.db.get_value(
			"Consent Document",
			document,
			["name", "document_type", "version", "is_active"],
			as_dict=True,
		)
		if not doc:
			frappe.throw(_("Consent Document {0} does not exist.").format(document))
		if not doc.is_active:
			frappe.throw(_("Consent Document {0} is not active.").format(document))
		if doc.document_type != expected_doc_type:
			frappe.throw(
				_("Consent Document {0} has type {1}, expected {2} for {3}.").format(
					document, doc.document_type, expected_doc_type, consent_type
				)
			)
		return doc

	active_doc = frappe.db.get_value(
		"Consent Document",
		{"document_type": expected_doc_type, "is_active": 1},
		["name", "document_type", "version", "is_active"],
		order_by="effective_from desc, modified desc",
		as_dict=True,
	)
	if not active_doc:
		frappe.throw(
			_("No active Consent Document found for document_type {0}.").format(expected_doc_type)
		)
	return active_doc


def _get_existing_active_consent(user, consent_type, consent_document):
	"""Return an existing accepted row for the same active consent document, if any."""
	if not frappe.db.exists("DocType", "User Consent"):
		return None

	return frappe.db.get_value(
		"User Consent",
		{
			"user": user,
			"consent_type": consent_type,
			"consent_document": consent_document,
			"status": "Accepted",
		},
		["name", "consent_session_id"],
		order_by="consented_at desc, creation desc",
		as_dict=True,
	)


def _get_request_ip(fallback=None):
	"""Return the server-observed client IP; use fallback only for direct Python calls/tests."""
	req = _get_bound_request()
	if req:
		request_ip = getattr(frappe.local, "request_ip", None)
		if request_ip:
			return str(request_ip).strip()
		remote_addr = getattr(req, "remote_addr", None)
		if remote_addr:
			return str(remote_addr).strip()
		environ = getattr(req, "environ", {}) or {}
		if environ.get("REMOTE_ADDR"):
			return str(environ["REMOTE_ADDR"]).strip()
		return None
	return (fallback or "").strip() or None


def _get_verified_guardian(user, channel, verification_ip):
	"""Return the active Guardian row that verifies the Student flow."""
	if not frappe.db.exists("DocType", "User Consent"):
		frappe.throw(_("User Consent DocType is not available."))

	filters = {
		"user": user,
		"consent_type": "guardian",
		"age_band_at_consent": "under_18",
		"status": "Accepted",
		"channel": channel,
	}
	if channel == "web_app":
		if not verification_ip:
			frappe.throw(_("Unable to verify web consent because the server IP is unavailable."))
		filters["ip_address"] = verification_ip

	guardian_row = frappe.db.get_value(
		"User Consent",
		filters,
		["name", "consent_session_id", "consent_document", "document_version"],
		order_by="consented_at desc, creation desc",
		as_dict=True,
	)
	if not guardian_row:
		frappe.throw(
			_(
				"No verified Guardian consent was found for this user, channel, and "
				"verification source. Complete Guardian consent first."
			)
		)

	active_guardian = _resolve_active_consent_document("guardian")
	if (
		guardian_row.consent_document != active_guardian.name
		or guardian_row.document_version != active_guardian.version
	):
		frappe.throw(
			_("The Guardian consent session does not match the current active document version.")
		)
	return guardian_row


def _capture_response(consent_name, session_id, status, consent_already_completed):
	"""Build the stable capture response with the pre-capture completion flag."""
	return {
		"user_consent": consent_name,
		"consent_session_id": session_id,
		"is_consent_complete": status["is_consent_complete"],
		"consent_already_completed": consent_already_completed,
	}


def _log_capture_failure(request_data, exc):
	"""Persist failed capture attempts to Integration Request without masking original errors."""
	unbound_request = _get_bound_request() is None
	if unbound_request:
		frappe.local.request = SimpleNamespace(headers={}, url=None)
	try:
		sanitized = {k: v for k, v in (request_data or {}).items() if v is not None}
		log_integration_request(
			request_data=sanitized,
			response_data={
				"message": str(exc),
				"status": "Failed",
				"data": None,
				"status_code": 400,
			},
			service_name=SERVICE_NAME,
			request_description="Capture user consent via API",
			error_data={
				"error": str(exc),
				"traceback": frappe.get_traceback(),
			},
			error_title=SERVICE_NAME,
		)
	except Exception as log_exc:
		frappe.log_error(
			f"Failed to log Integration Request for consent capture: {log_exc}\n{frappe.get_traceback()}",
			"User Consent Integration Request Error",
		)
	finally:
		if unbound_request and hasattr(frappe.local, "request"):
			delattr(frappe.local, "request")


@frappe.whitelist(allow_guest=True)
def get_active_consent_documents():
	"""
	Return currently active Consent Document records for `Adult`, `Guardian`, and `Student`.

	Sample Response (`message`):
		[
			{
				"name": "CD-2026-00001",
				"document_type": "Adult",
				"version": "v1",
				"title": "Solve Ninja Adult Consent & Privacy Terms (v1)",
				"effective_from": "2026-12-18 14:40:00",
				"content": "<p>...</p>",
				"file": null,
				"language": "en"
			},
			...
		]
	"""
	active_map = _get_active_documents_map()
	return [active_map[doc_type] for doc_type in DOCUMENT_TYPES if doc_type in active_map]


@frappe.whitelist(allow_guest=True, methods=["POST"])
def capture_user_consent(
	user=None,
	mobile=None,
	consent_type=None,
	document=None,
	document_type=None,
	channel=None,
	age_band=None,
	consented_at=None,
	consent_session_id=None,
	guardian_name=None,
	guardian_relationship=None,
	ip_address=None,
	user_agent=None,
):
	"""
	Record an immutable `User Consent` row for `whatsapp_bot` (Glific) or `web_app`.

	Rules enforced:
		- `channel` must be explicitly `"whatsapp_bot"` or `"web_app"` (never inferred from `wa_id`).
		- `age_band` must be explicitly `"18_plus"` or `"under_18"` (`D-01`, never derived from DOB/YOB).
		- `consent_type` must match `age_band` (`18_plus` -> `adult_self`; `under_18` -> `guardian`/`student_self`).
		- `guardian_name` is required when `consent_type == "guardian"`.
		- `consent_session_id` is generated and stored by the server for audit correlation only;
		  Student verification uses the same user plus channel/IP, not a client-provided session ID.
		- Failures are logged to `Integration Request` via `solve_ninja.utils.log_integration_request`.

	Sample Glific (`whatsapp_bot`) Adult Request:
		{
			"mobile": "919876543210",
			"consent_type": "adult_self",
			"document_type": "Adult",
			"channel": "whatsapp_bot",
			"age_band": "18_plus"
		}

	Sample Response:
		{
			"user_consent": "UC-2026-000001",
			"consent_session_id": null,
			"is_consent_complete": true,
			"consent_already_completed": false
		}
	"""
	params = _extract_request_params(
		{
			"user": user,
			"mobile": mobile,
			"consent_type": consent_type,
			"document": document,
			"document_type": document_type,
			"channel": channel,
			"age_band": age_band,
			"consented_at": consented_at,
			"consent_session_id": consent_session_id,
			"guardian_name": guardian_name,
			"guardian_relationship": guardian_relationship,
			"ip_address": ip_address,
			"user_agent": user_agent,
		}
	)

	write_attempted = False

	try:
		resolved_user = _resolve_user(
			user=params.get("user"),
			mobile=params.get("mobile"),
			allow_session_fallback=True,
		)

		channel_val = (params.get("channel") or "").strip()
		if channel_val not in VALID_CHANNELS:
			frappe.throw(
				_("Invalid or missing channel: {0}. Must be explicitly one of {1}.").format(
					channel_val or "<empty>", ", ".join(VALID_CHANNELS)
				)
			)

		_require_consent_access(resolved_user, channel_val)

		age_band_val = (params.get("age_band") or "").strip()
		if age_band_val not in VALID_AGE_BANDS:
			frappe.throw(
				_("Invalid or missing age_band: {0}. Must be explicitly one of {1}.").format(
					age_band_val or "<empty>", ", ".join(VALID_AGE_BANDS)
				)
			)

		consent_type_val = (params.get("consent_type") or "").strip()
		allowed_types = AGE_BAND_REQUIRED_CONSENT_TYPES[age_band_val]
		if consent_type_val not in allowed_types:
			frappe.throw(
				_("Invalid consent_type {0} for age_band {1}. Expected one of {2}.").format(
					consent_type_val or "<empty>", age_band_val, ", ".join(allowed_types)
				)
			)

		active_doc = _resolve_active_consent_document(
			consent_type=consent_type_val,
			document=(params.get("document") or "").strip() or None,
			document_type=(params.get("document_type") or "").strip() or None,
		)
		status_before = get_user_consent_status(user=resolved_user)
		consent_already_completed = bool(status_before["is_consent_complete"])

		guardian_name_val = (params.get("guardian_name") or "").strip() or None
		if consent_type_val == "guardian" and not guardian_name_val:
			frappe.throw(_("guardian_name is required when consent_type is guardian."))

		session_id_val = None
		existing_consent = _get_existing_active_consent(
			resolved_user, consent_type_val, active_doc.name
		)

		if consent_type_val == "guardian":
			if existing_consent:
				status = get_user_consent_status(user=resolved_user)
				return _capture_response(
					existing_consent.name,
					existing_consent.consent_session_id,
					status,
					consent_already_completed,
				)
			session_id_val = str(uuid.uuid4())
		elif consent_type_val == "student_self":
			verification_ip = _get_request_ip(params.get("ip_address"))
			guardian_row = _get_verified_guardian(
				resolved_user, channel_val, verification_ip
			)
			session_id_val = guardian_row.consent_session_id or str(uuid.uuid4())
			if existing_consent:
				status = get_user_consent_status(user=resolved_user)
				return _capture_response(
					existing_consent.name,
					existing_consent.consent_session_id,
					status,
					consent_already_completed,
				)
		elif existing_consent:
			status = get_user_consent_status(user=resolved_user)
			return _capture_response(
				existing_consent.name,
				existing_consent.consent_session_id,
				status,
				consent_already_completed,
			)

		# Only WhatsApp and administrators may report an earlier time.
		consented_at_raw = params.get("consented_at") if channel_val == "whatsapp_bot" or is_service() else None
		consented_at_val = get_datetime(consented_at_raw) if consented_at_raw else now_datetime()

		req = _get_bound_request()
		req_headers = getattr(req, "headers", None) if req else None
		ip_val = _get_request_ip(params.get("ip_address"))
		ua_val = (params.get("user_agent") or "").strip() or (
			req_headers.get("User-Agent") if req_headers else None
		)

		consent_doc = frappe.get_doc(
			{
				"doctype": "User Consent",
				"user": resolved_user,
				"consent_type": consent_type_val,
				"consent_document": active_doc.name,
				"document_type": active_doc.document_type,
				"document_version": active_doc.version,
				"consented_at": consented_at_val,
				"channel": channel_val,
				"age_band_at_consent": age_band_val,
				"status": "Accepted",
				"consent_session_id": session_id_val,
				"guardian_name": guardian_name_val,
				"guardian_relationship": (params.get("guardian_relationship") or "").strip() or None,
				"ip_address": ip_val,
				"user_agent": ua_val,
			}
		)
		write_attempted = True
		consent_doc.insert(ignore_permissions=True)

		status = get_user_consent_status(user=resolved_user)
		return _capture_response(
			consent_doc.name,
			consent_doc.consent_session_id,
			status,
			consent_already_completed,
		)
	except Exception as exc:
		if write_attempted:
			try:
				frappe.db.rollback()
			except Exception:
				# Preserve the original capture failure if rollback itself fails.
				pass
		_log_capture_failure(params, exc)
		raise


@frappe.whitelist(allow_guest=True)
def get_user_consent_status(user=None, mobile=None):
	"""
	Evaluate a user's consent completeness against **currently active** Consent Documents.

	Sample Response (`message`) — Minor after Guardian step only:
		{
			"user": "919876543210@solveninja.org",
			"is_consent_complete": false,
			"age_band": "under_18",
			"missing_consent_types": ["student_self"],
			"accepted_documents": [
				{
					"user_consent": "UC-2026-000002",
					"consent_type": "guardian",
					"consent_document": "CD-2026-00002",
					"document_type": "Guardian",
					"document_version": "v1",
					"consented_at": "2026-12-18 14:45:00",
					"channel": "whatsapp_bot",
					"age_band_at_consent": "under_18",
					"consent_session_id": "550e8400-e29b-41d4-a716-446655440000"
				}
			]
		}
	"""
	resolved_user = _resolve_user(user=user, mobile=mobile, allow_session_fallback=True)
	_require_consent_access(resolved_user)
	active_map = _get_active_documents_map()

	if not frappe.db.exists("DocType", "User Consent"):
		return {
			"user": resolved_user,
			"is_consent_complete": False,
			"age_band": None,
			"missing_consent_types": [],
			"accepted_documents": [],
		}

	accepted_rows = frappe.get_all(
		"User Consent",
		filters={"user": resolved_user, "status": "Accepted"},
		fields=[
			"name as user_consent",
			"consent_type",
			"consent_document",
			"document_type",
			"document_version",
			"consented_at",
			"channel",
			"age_band_at_consent",
			"consent_session_id",
		],
		order_by="consented_at desc, creation desc",
		ignore_permissions=True,
	)

	# Keep the latest Accepted record matching the currently active document for each consent_type
	active_accepted_by_type = {}
	for row in accepted_rows:
		expected_doc_type = CONSENT_TYPE_TO_DOCUMENT_TYPE.get(row.consent_type)
		active_doc = active_map.get(expected_doc_type) if expected_doc_type else None
		if not active_doc:
			continue
		if (
			row.consent_document == active_doc.name
			and row.document_version == active_doc.version
			and row.consent_type not in active_accepted_by_type
		):
			active_accepted_by_type[row.consent_type] = row

	# Determine age_band from latest active-version acceptance, falling back to latest historical acceptance
	age_band = None
	if active_accepted_by_type:
		latest_active = max(
			active_accepted_by_type.values(),
			key=lambda r: r.consented_at or now_datetime(),
		)
		age_band = latest_active.age_band_at_consent
	elif accepted_rows:
		age_band = accepted_rows[0].age_band_at_consent

	if age_band in AGE_BAND_REQUIRED_CONSENT_TYPES:
		required_types = AGE_BAND_REQUIRED_CONSENT_TYPES[age_band]
		missing_consent_types = [
			ct
			for ct in required_types
			if ct not in active_accepted_by_type
			or CONSENT_TYPE_TO_DOCUMENT_TYPE[ct] not in active_map
		]
		is_consent_complete = len(missing_consent_types) == 0
	else:
		missing_consent_types = []
		is_consent_complete = False

	accepted_documents = [
		active_accepted_by_type[ct]
		for ct in ("adult_self", "guardian", "student_self")
		if ct in active_accepted_by_type
	]

	return {
		"user": resolved_user,
		"is_consent_complete": is_consent_complete,
		"age_band": age_band,
		"missing_consent_types": missing_consent_types,
		"accepted_documents": accepted_documents,
	}
