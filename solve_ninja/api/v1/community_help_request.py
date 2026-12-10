# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""Marketplace Community Help APIs."""

import frappe
from samaaja.api.common import custom_response

from solve_ninja.models.result import Result
from solve_ninja.services.community_help_manager import CommunityHelpManager
from solve_ninja.utils import parse_request_data


def _safe_parse():
	try:
		return parse_request_data() or {}
	except Exception:
		return frappe.local.form_dict or {}


def _params():
	"""Merge JSON body + form/query params for list/get style calls."""
	data = {}
	data.update(frappe.local.form_dict or {})
	try:
		parsed = parse_request_data()
		if isinstance(parsed, dict):
			data.update(parsed)
	except Exception:
		pass
	return data


@frappe.whitelist(methods=["POST"])
def create():
	"""
	Create a Community Help Request (logged-in).

	Body:
	- need_help_with / need (required)
	- support_needed / support (required)
	- state, city (required; Samaaja States / Samaaja Cities)
	- guidelines_accepted / agreed (required truthy)
	- attachment1, attachment2 (optional file URLs)
	- source (optional, default Marketplace)
	"""
	try:
		return CommunityHelpManager.create(_safe_parse()).to_custom_response()
	except Exception as e:
		frappe.log_error(
			f"community_help_request.create: {e}\n{frappe.get_traceback()}",
			"Community Help API Error",
		)
		return custom_response(
			message="Failed to create help request",
			data={"error": str(e)},
			status_code=500,
			error=True,
		)


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def list():
	"""
	List public Community Help Requests.

	Params:
	- limit_start / start, limit / page_length
	- scope: mine | responses | (empty = public feed)
	- search / q
	- include_closed: 0/1 (staff/owner use; default 0)
	"""
	try:
		return CommunityHelpManager.list_requests(_params()).to_custom_response()
	except Exception as e:
		frappe.log_error(
			f"community_help_request.list: {e}\n{frappe.get_traceback()}",
			"Community Help API Error",
		)
		return custom_response(
			message="Failed to list help requests",
			data={"error": str(e)},
			status_code=500,
			error=True,
		)


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def get(id=None, help_request=None):
	"""Get one Community Help Request by id."""
	try:
		params = _params()
		request_id = id or help_request or params.get("id") or params.get("help_request")
		return CommunityHelpManager.get(request_id).to_custom_response()
	except Exception as e:
		frappe.log_error(
			f"community_help_request.get: {e}\n{frappe.get_traceback()}",
			"Community Help API Error",
		)
		return custom_response(
			message="Failed to get help request",
			data={"error": str(e)},
			status_code=500,
			error=True,
		)


@frappe.whitelist(methods=["POST"])
def update():
	"""Owner (or staff) update of an Open request."""
	try:
		return CommunityHelpManager.update(_safe_parse()).to_custom_response()
	except Exception as e:
		frappe.log_error(
			f"community_help_request.update: {e}\n{frappe.get_traceback()}",
			"Community Help API Error",
		)
		return custom_response(
			message="Failed to update help request",
			data={"error": str(e)},
			status_code=500,
			error=True,
		)


@frappe.whitelist(methods=["POST"])
def close():
	"""Owner (or staff) soft-close a request (status=Closed; hidden from public list)."""
	try:
		return CommunityHelpManager.close(_safe_parse()).to_custom_response()
	except Exception as e:
		frappe.log_error(
			f"community_help_request.close: {e}\n{frappe.get_traceback()}",
			"Community Help API Error",
		)
		return custom_response(
			message="Failed to close help request",
			data={"error": str(e)},
			status_code=500,
			error=True,
		)


@frappe.whitelist(methods=["POST"])
def express_interest():
	"""
	Express interest on a request (logged-in).

	Body:
	- help_request / id (required)
	- how_can_help (required, min 15 chars)
	"""
	try:
		return CommunityHelpManager.express_interest(_safe_parse()).to_custom_response()
	except Exception as e:
		frappe.log_error(
			f"community_help_request.express_interest: {e}\n{frappe.get_traceback()}",
			"Community Help API Error",
		)
		return custom_response(
			message="Failed to express interest",
			data={"error": str(e)},
			status_code=500,
			error=True,
		)


@frappe.whitelist(methods=["POST"])
def withdraw_interest():
	"""Withdraw interest (soft status=Withdrawn). Body: help_request / id."""
	try:
		return CommunityHelpManager.withdraw_interest(_safe_parse()).to_custom_response()
	except Exception as e:
		frappe.log_error(
			f"community_help_request.withdraw_interest: {e}\n{frappe.get_traceback()}",
			"Community Help API Error",
		)
		return custom_response(
			message="Failed to withdraw interest",
			data={"error": str(e)},
			status_code=500,
			error=True,
		)


@frappe.whitelist(methods=["GET", "POST"])
def list_interests(help_request=None, id=None):
	"""List Active interests for a request (author or staff only)."""
	try:
		params = _params()
		request_id = help_request or id or params.get("help_request") or params.get("id")
		return CommunityHelpManager.list_interests(request_id).to_custom_response()
	except Exception as e:
		frappe.log_error(
			f"community_help_request.list_interests: {e}\n{frappe.get_traceback()}",
			"Community Help API Error",
		)
		return custom_response(
			message="Failed to list interests",
			data={"error": str(e)},
			status_code=500,
			error=True,
		)
