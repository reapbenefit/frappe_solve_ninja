# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

import frappe
from frappe.utils import cint, get_url, getdate, now_datetime

from solve_ninja.models.result import Result

REQUEST_DOCTYPE = "Community Help Request"
INTEREST_DOCTYPE = "Community Help Interest"
PUBLIC_STATUSES = ("Open", "In Progress")
DEFAULT_LIMIT = 20
MAX_LIMIT = 50
NEED_MIN_LEN = 8
SUPPORT_MIN_LEN = 8
HOW_CAN_HELP_MIN_LEN = 15
TITLE_MAX_LEN = 90


class CommunityHelpManager:
	"""Domain manager for Marketplace Community Help requests + interests."""

	# ---------- create / update / close ----------

	@classmethod
	def create(cls, request_data: Dict[str, Any]) -> Result:
		user = frappe.session.user
		if not user or user == "Guest":
			return Result.bad_request(message="Login required to create a help request")

		try:
			payload = cls._validated_request_payload(request_data, require_guidelines=True)
			title = cls._make_title(payload["need_help_with"])
			doc = frappe.get_doc(
				{
					"doctype": REQUEST_DOCTYPE,
					"user": user,
					"title": title,
					"need_help_with": payload["need_help_with"],
					"support_needed": payload["support_needed"],
					"state": payload["state"],
					"city": payload["city"],
					"attachment1": payload.get("attachment1") or None,
					"attachment2": payload.get("attachment2") or None,
					"guidelines_accepted": 1,
					"guidelines_accepted_on": now_datetime(),
					"status": "Open",
					"source": payload.get("source") or "Marketplace",
				}
			)
			doc.insert(ignore_permissions=True)
			return Result.success(
				message="Help request created successfully",
				data=cls._serialize_request(doc.as_dict(), viewer=user, include_detail=True),
			)
		except frappe.ValidationError as exc:
			return Result.bad_request(message=str(exc))
		except Exception as exc:
			frappe.log_error(
				f"CommunityHelpManager.create: {exc}\n{frappe.get_traceback()}",
				"Community Help API Error",
			)
			return Result.failure(
				message="Failed to create help request",
				error_data={"error": str(exc), "traceback": frappe.get_traceback()},
			)

	@classmethod
	def update(cls, request_data: Dict[str, Any]) -> Result:
		user = frappe.session.user
		if not user or user == "Guest":
			return Result.bad_request(message="Login required")

		request_id = (request_data.get("id") or request_data.get("help_request") or "").strip()
		if not request_id:
			return Result.bad_request(message="Missing help request id")

		try:
			if not frappe.db.exists(REQUEST_DOCTYPE, request_id):
				return Result.not_found(message="Help request not found")

			doc = frappe.get_doc(REQUEST_DOCTYPE, request_id)
			if doc.user != user and not cls._is_staff(user):
				return Result.bad_request(message="You can only edit your own help request")
			if doc.status == "Closed" and not cls._is_staff(user):
				return Result.bad_request(message="Closed requests cannot be edited")

			payload = cls._validated_request_payload(
				request_data,
				require_guidelines=False,
				partial=True,
				existing=doc,
			)

			if "need_help_with" in payload:
				doc.need_help_with = payload["need_help_with"]
				doc.title = cls._make_title(payload["need_help_with"])
			if "support_needed" in payload:
				doc.support_needed = payload["support_needed"]
			if "state" in payload:
				doc.state = payload["state"]
			if "city" in payload:
				doc.city = payload["city"]
			if "attachment1" in request_data:
				doc.attachment1 = payload.get("attachment1") or None
			if "attachment2" in request_data:
				doc.attachment2 = payload.get("attachment2") or None
			if cls._is_staff(user) and request_data.get("status") in (
				"Open",
				"In Progress",
				"Closed",
			):
				doc.status = request_data.get("status")

			doc.save(ignore_permissions=True)
			return Result.success(
				message="Help request updated",
				data=cls._serialize_request(doc.as_dict(), viewer=user, include_detail=True),
			)
		except frappe.ValidationError as exc:
			return Result.bad_request(message=str(exc))
		except Exception as exc:
			frappe.log_error(
				f"CommunityHelpManager.update: {exc}\n{frappe.get_traceback()}",
				"Community Help API Error",
			)
			return Result.failure(
				message="Failed to update help request",
				error_data={"error": str(exc), "traceback": frappe.get_traceback()},
			)

	@classmethod
	def close(cls, request_data: Dict[str, Any]) -> Result:
		user = frappe.session.user
		if not user or user == "Guest":
			return Result.bad_request(message="Login required")

		request_id = (request_data.get("id") or request_data.get("help_request") or "").strip()
		if not request_id:
			return Result.bad_request(message="Missing help request id")

		try:
			if not frappe.db.exists(REQUEST_DOCTYPE, request_id):
				return Result.not_found(message="Help request not found")

			doc = frappe.get_doc(REQUEST_DOCTYPE, request_id)
			if doc.user != user and not cls._is_staff(user):
				return Result.bad_request(message="You can only close your own help request")

			doc.status = "Closed"
			doc.save(ignore_permissions=True)
			return Result.success(
				message="Help request closed",
				data=cls._serialize_request(doc.as_dict(), viewer=user, include_detail=True),
			)
		except Exception as exc:
			frappe.log_error(
				f"CommunityHelpManager.close: {exc}\n{frappe.get_traceback()}",
				"Community Help API Error",
			)
			return Result.failure(
				message="Failed to close help request",
				error_data={"error": str(exc), "traceback": frappe.get_traceback()},
			)

	# ---------- list / get ----------

	@classmethod
	def list_requests(cls, params: Dict[str, Any]) -> Result:
		try:
			viewer = frappe.session.user
			limit_start = max(cint(params.get("limit_start") or params.get("start") or 0), 0)
			limit = min(max(cint(params.get("limit") or params.get("page_length") or DEFAULT_LIMIT), 1), MAX_LIMIT)
			scope = (params.get("scope") or "").strip().lower()
			search = (params.get("search") or params.get("q") or "").strip()
			include_closed = cint(params.get("include_closed") or 0)

			filters: Dict[str, Any] = {}
			if not include_closed:
				filters["status"] = ["in", list(PUBLIC_STATUSES)]

			if scope == "mine":
				if not viewer or viewer == "Guest":
					return Result.bad_request(message="Login required for My requests")
				filters["user"] = viewer
			elif scope == "responses":
				if not viewer or viewer == "Guest":
					return Result.bad_request(message="Login required for My responses")
				request_ids = frappe.get_all(
					INTEREST_DOCTYPE,
					filters={"user": viewer, "status": "Active"},
					pluck="help_request",
				)
				if not request_ids:
					return Result.success(
						message="Help requests retrieved",
						data={"requests": [], "limit_start": limit_start, "limit": limit},
					)
				filters["name"] = ["in", request_ids]

			or_filters = None
			if search:
				or_filters = [
					["title", "like", f"%{search}%"],
					["need_help_with", "like", f"%{search}%"],
					["support_needed", "like", f"%{search}%"],
					["city", "like", f"%{search}%"],
				]

			rows = frappe.get_all(
				REQUEST_DOCTYPE,
				filters=filters,
				or_filters=or_filters,
				fields=[
					"name",
					"user",
					"title",
					"need_help_with",
					"support_needed",
					"state",
					"city",
					"attachment1",
					"attachment2",
					"status",
					"source",
					"creation",
					"modified",
				],
				order_by="creation desc",
				limit_start=limit_start,
				limit_page_length=limit,
			)

			interested_ids = cls._active_interest_request_ids(
				viewer, [row.name for row in rows]
			)
			authors = cls._fetch_authors({row.user for row in rows if row.user})

			items = [
				cls._serialize_request(
					row,
					viewer=viewer,
					include_detail=False,
					interested_ids=interested_ids,
					authors=authors,
				)
				for row in rows
			]
			return Result.success(
				message="Help requests retrieved",
				data={"requests": items, "limit_start": limit_start, "limit": limit},
			)
		except Exception as exc:
			frappe.log_error(
				f"CommunityHelpManager.list_requests: {exc}\n{frappe.get_traceback()}",
				"Community Help API Error",
			)
			return Result.failure(
				message="Failed to list help requests",
				error_data={"error": str(exc), "traceback": frappe.get_traceback()},
			)

	@classmethod
	def get(cls, request_id: str) -> Result:
		request_id = (request_id or "").strip()
		if not request_id:
			return Result.bad_request(message="Missing help request id")

		try:
			if not frappe.db.exists(REQUEST_DOCTYPE, request_id):
				return Result.not_found(message="Help request not found")

			doc = frappe.get_doc(REQUEST_DOCTYPE, request_id)
			viewer = frappe.session.user

			# Closed requests: owner/staff only
			if doc.status == "Closed" and doc.user != viewer and not cls._is_staff(viewer):
				return Result.not_found(message="Help request not found")

			data = cls._serialize_request(doc.as_dict(), viewer=viewer, include_detail=True)
			return Result.success(message="Help request retrieved", data=data)
		except Exception as exc:
			frappe.log_error(
				f"CommunityHelpManager.get: {exc}\n{frappe.get_traceback()}",
				"Community Help API Error",
			)
			return Result.failure(
				message="Failed to get help request",
				error_data={"error": str(exc), "traceback": frappe.get_traceback()},
			)

	# ---------- interest ----------

	@classmethod
	def express_interest(cls, request_data: Dict[str, Any]) -> Result:
		user = frappe.session.user
		if not user or user == "Guest":
			return Result.bad_request(message="Login required to express interest")

		request_id = (request_data.get("help_request") or request_data.get("id") or "").strip()
		how_can_help = (request_data.get("how_can_help") or "").strip()

		if not request_id:
			return Result.bad_request(message="Missing help_request")
		if len(how_can_help) < HOW_CAN_HELP_MIN_LEN:
			return Result.bad_request(
				message=f"Please describe how you can help (at least {HOW_CAN_HELP_MIN_LEN} characters)"
			)

		try:
			if not frappe.db.exists(REQUEST_DOCTYPE, request_id):
				return Result.not_found(message="Help request not found")

			req_user, req_status = frappe.db.get_value(
				REQUEST_DOCTYPE, request_id, ["user", "status"]
			)
			if req_status == "Closed":
				return Result.bad_request(message="This help request is closed")
			if req_user == user:
				return Result.bad_request(message="You cannot express interest on your own help request")

			existing_name = frappe.db.get_value(
				INTEREST_DOCTYPE,
				{"help_request": request_id, "user": user},
				"name",
			)
			if existing_name:
				doc = frappe.get_doc(INTEREST_DOCTYPE, existing_name)
				doc.how_can_help = how_can_help
				doc.status = "Active"
				doc.save(ignore_permissions=True)
			else:
				doc = frappe.get_doc(
					{
						"doctype": INTEREST_DOCTYPE,
						"help_request": request_id,
						"user": user,
						"how_can_help": how_can_help,
						"status": "Active",
					}
				)
				doc.insert(ignore_permissions=True)

			return Result.success(
				message="Interest recorded",
				data={
					"id": doc.name,
					"help_request": request_id,
					"how_can_help": doc.how_can_help,
					"status": doc.status,
					"responded": True,
				},
			)
		except frappe.ValidationError as exc:
			return Result.bad_request(message=str(exc))
		except Exception as exc:
			frappe.log_error(
				f"CommunityHelpManager.express_interest: {exc}\n{frappe.get_traceback()}",
				"Community Help API Error",
			)
			return Result.failure(
				message="Failed to express interest",
				error_data={"error": str(exc), "traceback": frappe.get_traceback()},
			)

	@classmethod
	def withdraw_interest(cls, request_data: Dict[str, Any]) -> Result:
		user = frappe.session.user
		if not user or user == "Guest":
			return Result.bad_request(message="Login required")

		request_id = (request_data.get("help_request") or request_data.get("id") or "").strip()
		if not request_id:
			return Result.bad_request(message="Missing help_request")

		try:
			existing_name = frappe.db.get_value(
				INTEREST_DOCTYPE,
				{"help_request": request_id, "user": user},
				"name",
			)
			if not existing_name:
				return Result.not_found(message="Interest not found")

			doc = frappe.get_doc(INTEREST_DOCTYPE, existing_name)
			doc.status = "Withdrawn"
			doc.save(ignore_permissions=True)
			return Result.success(
				message="Interest withdrawn",
				data={
					"id": doc.name,
					"help_request": request_id,
					"status": doc.status,
					"responded": False,
				},
			)
		except Exception as exc:
			frappe.log_error(
				f"CommunityHelpManager.withdraw_interest: {exc}\n{frappe.get_traceback()}",
				"Community Help API Error",
			)
			return Result.failure(
				message="Failed to withdraw interest",
				error_data={"error": str(exc), "traceback": frappe.get_traceback()},
			)

	@classmethod
	def list_interests(cls, request_id: str) -> Result:
		user = frappe.session.user
		if not user or user == "Guest":
			return Result.bad_request(message="Login required")

		request_id = (request_id or "").strip()
		if not request_id:
			return Result.bad_request(message="Missing help_request")

		try:
			if not frappe.db.exists(REQUEST_DOCTYPE, request_id):
				return Result.not_found(message="Help request not found")

			owner = frappe.db.get_value(REQUEST_DOCTYPE, request_id, "user")
			if owner != user and not cls._is_staff(user):
				return Result.bad_request(message="Only the request author or staff can view interests")

			rows = frappe.get_all(
				INTEREST_DOCTYPE,
				filters={"help_request": request_id, "status": "Active"},
				fields=["name", "user", "how_can_help", "status", "creation"],
				order_by="creation desc",
			)
			authors = cls._fetch_authors({row.user for row in rows if row.user})
			items = []
			for row in rows:
				author = authors.get(row.user) or {}
				items.append(
					{
						"id": row.name,
						"user": row.user,
						"how_can_help": row.how_can_help,
						"status": row.status,
						"creation": row.creation,
						"author": {
							"username": author.get("username") or "",
							"full_name": author.get("full_name") or "",
							"first_name": author.get("first_name") or "",
							"user_image": cls._public_file_url(author.get("user_image")),
						},
					}
				)
			return Result.success(
				message="Interests retrieved",
				data={"help_request": request_id, "interests": items},
			)
		except Exception as exc:
			frappe.log_error(
				f"CommunityHelpManager.list_interests: {exc}\n{frappe.get_traceback()}",
				"Community Help API Error",
			)
			return Result.failure(
				message="Failed to list interests",
				error_data={"error": str(exc), "traceback": frappe.get_traceback()},
			)

	# ---------- helpers ----------

	@classmethod
	def _validated_request_payload(
		cls,
		request_data: Dict[str, Any],
		require_guidelines: bool,
		partial: bool = False,
		existing: Any = None,
	) -> Dict[str, Any]:
		out: Dict[str, Any] = {}

		if not partial:
			need_val = cls._clean_text(request_data.get("need_help_with") or request_data.get("need")) or ""
			support_val = cls._clean_text(request_data.get("support_needed") or request_data.get("support")) or ""
			state_val = cls._clean_text(request_data.get("state")) or ""
			city_val = cls._clean_text(request_data.get("city")) or ""

			if len(need_val) < NEED_MIN_LEN:
				raise frappe.ValidationError(
					f"Please describe what you need help with (at least {NEED_MIN_LEN} characters)"
				)
			if len(support_val) < SUPPORT_MIN_LEN:
				raise frappe.ValidationError(
					f"Please describe the support you need (at least {SUPPORT_MIN_LEN} characters)"
				)
			if not state_val:
				raise frappe.ValidationError("State is required")
			if not city_val:
				raise frappe.ValidationError("City is required")
			accepted = request_data.get("guidelines_accepted")
			if accepted is None:
				accepted = request_data.get("agreed")
			if require_guidelines and not cint(accepted):
				raise frappe.ValidationError("Guidelines must be accepted")

			cls._assert_location(state_val, city_val)
			return {
				"need_help_with": need_val,
				"support_needed": support_val,
				"state": state_val,
				"city": city_val,
				"attachment1": cls._clean_text(request_data.get("attachment1")) or None,
				"attachment2": cls._clean_text(request_data.get("attachment2")) or None,
				"source": cls._clean_text(request_data.get("source")) or "Marketplace",
			}

		if "need_help_with" in request_data or "need" in request_data:
			need_val = cls._clean_text(request_data.get("need_help_with") or request_data.get("need")) or ""
			if len(need_val) < NEED_MIN_LEN:
				raise frappe.ValidationError(
					f"Please describe what you need help with (at least {NEED_MIN_LEN} characters)"
				)
			out["need_help_with"] = need_val
		if "support_needed" in request_data or "support" in request_data:
			support_val = cls._clean_text(request_data.get("support_needed") or request_data.get("support")) or ""
			if len(support_val) < SUPPORT_MIN_LEN:
				raise frappe.ValidationError(
					f"Please describe the support you need (at least {SUPPORT_MIN_LEN} characters)"
				)
			out["support_needed"] = support_val

		state_val = cls._clean_text(request_data.get("state")) if "state" in request_data else None
		city_val = cls._clean_text(request_data.get("city")) if "city" in request_data else None
		if state_val is not None:
			out["state"] = state_val
		if city_val is not None:
			out["city"] = city_val

		final_state = state_val if state_val is not None else (existing.state if existing else None)
		final_city = city_val if city_val is not None else (existing.city if existing else None)
		if final_state and final_city:
			cls._assert_location(final_state, final_city)

		if "attachment1" in request_data:
			out["attachment1"] = cls._clean_text(request_data.get("attachment1")) or None
		if "attachment2" in request_data:
			out["attachment2"] = cls._clean_text(request_data.get("attachment2")) or None

		return out

	@staticmethod
	def _assert_location(state: str, city: str) -> None:
		if not frappe.db.exists("Samaaja States", state):
			raise frappe.ValidationError(f"Invalid state: {state}")
		if not frappe.db.exists("Samaaja Cities", city):
			raise frappe.ValidationError(f"Invalid city: {city}")
		city_state = frappe.db.get_value("Samaaja Cities", city, "state")
		if city_state and city_state != state:
			raise frappe.ValidationError(f"City '{city}' does not belong to state '{state}'")

	@staticmethod
	def _make_title(need: str) -> str:
		raw = " ".join((need or "").split())
		if not raw:
			return "Help request"
		return raw if len(raw) <= TITLE_MAX_LEN else f"{raw[: TITLE_MAX_LEN - 1]}…"

	@staticmethod
	def _clean_text(value: Any) -> Optional[str]:
		if value is None:
			return None
		text = str(value).strip()
		return text

	@staticmethod
	def _is_staff(user: str) -> bool:
		if not user or user == "Guest":
			return False
		roles = set(frappe.get_roles(user))
		return bool(roles.intersection({"System Manager", "Administrator", "Mentorship Manager"}))

	@staticmethod
	def _public_file_url(path: Optional[str]) -> Optional[str]:
		if not path:
			return None
		if str(path).startswith("http://") or str(path).startswith("https://"):
			return path
		return f"{get_url()}{path}"

	@staticmethod
	def _format_posted_label(creation) -> str:
		if not creation:
			return ""
		d = getdate(creation)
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

	@staticmethod
	def _split_paras(text: Optional[str]) -> List[str]:
		raw = (text or "").strip()
		if not raw:
			return []
		parts = [p.strip() for p in raw.replace("\r\n", "\n").split("\n\n") if p.strip()]
		return parts or [raw]

	@classmethod
	def _fetch_authors(cls, user_ids: Set[str]) -> Dict[str, Dict[str, Any]]:
		if not user_ids:
			return {}
		rows = frappe.get_all(
			"User",
			filters={"name": ["in", list(user_ids)]},
			fields=["name", "username", "full_name", "first_name", "user_image"],
		)
		return {row.name: row for row in rows}

	@classmethod
	def _active_interest_request_ids(cls, viewer: str, request_ids: List[str]) -> Set[str]:
		if not viewer or viewer == "Guest" or not request_ids:
			return set()
		rows = frappe.get_all(
			INTEREST_DOCTYPE,
			filters={
				"user": viewer,
				"status": "Active",
				"help_request": ["in", request_ids],
			},
			pluck="help_request",
		)
		return set(rows)

	@classmethod
	def _serialize_request(
		cls,
		row: Any,
		viewer: str,
		include_detail: bool = False,
		interested_ids: Optional[Set[str]] = None,
		authors: Optional[Dict[str, Dict[str, Any]]] = None,
	) -> Dict[str, Any]:
		# row may be dict / Document / frappe._dict
		get = row.get if hasattr(row, "get") else lambda k, d=None: getattr(row, k, d)
		name = get("name")
		user = get("user")
		creation = get("creation")
		authors = authors or cls._fetch_authors({user} if user else set())
		author_doc = authors.get(user) or {}

		if interested_ids is None:
			interested_ids = cls._active_interest_request_ids(viewer, [name] if name else [])

		i_am_interested = name in interested_ids
		my_how_can_help = None
		if include_detail and i_am_interested and viewer and viewer != "Guest":
			my_how_can_help = frappe.db.get_value(
				INTEREST_DOCTYPE,
				{"help_request": name, "user": viewer, "status": "Active"},
				"how_can_help",
			)

		images = [
			url
			for url in (
				cls._public_file_url(get("attachment1")),
				cls._public_file_url(get("attachment2")),
			)
			if url
		]

		posted_on = str(getdate(creation)) if creation else ""
		author_name = (
			author_doc.get("full_name")
			or author_doc.get("first_name")
			or author_doc.get("username")
			or ""
		)

		scope = ""
		if viewer and viewer != "Guest" and user == viewer:
			scope = "mine"
		elif i_am_interested:
			scope = "responses"

		data = {
			"id": name,
			"title": get("title") or "",
			"author": author_name,
			"author_username": author_doc.get("username") or "",
			"author_user": user,
			"postedOn": posted_on,
			"postedLabel": cls._format_posted_label(creation),
			"city": get("city") or "",
			"state": get("state") or "",
			"status": get("status") or "",
			"responded": bool(i_am_interested),
			"i_am_interested": bool(i_am_interested),
			"images": images,
			"attachment1": cls._public_file_url(get("attachment1")),
			"attachment2": cls._public_file_url(get("attachment2")),
			"scope": scope,
			"creation": creation,
		}

		if include_detail:
			need = get("need_help_with") or ""
			support = get("support_needed") or ""
			data.update(
				{
					"need_help_with": need,
					"support_needed": support,
					"body": cls._split_paras(need),
					"helpNeeded": cls._split_paras(support),
					"guidelines_accepted": cint(get("guidelines_accepted")),
					"source": get("source") or "",
					"my_how_can_help": my_how_can_help,
				}
			)

		return data
