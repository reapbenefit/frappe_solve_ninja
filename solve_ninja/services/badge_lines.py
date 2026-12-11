# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""
One OpenAI call per action writes What you did / How you can say it.

The call sits on the existing AI wrapper. It does not run inside the points
award, and it does not call CMP. The person's message, the badge, and the
reason that badge was given are the inputs. A pair is kept for every badge
the model writes. Words outside the message mark the pair thin. They do not
drop it. A missing or badly shaped pair gets one more call, and is still
kept when both sentences were written. Empty text and a no-action message
store nothing.
Other AI calls keep the wrapper default.

create_events queues that call after it commits, and only when the site
config badge_lines_instant is on. The model call runs in the worker.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, now_datetime
from pydantic import BaseModel, Field

from solve_ninja.services.ai_manager import (
	_load_prompt,
	_token_counts,
	run_llm_responses_with_instructor,
)

# This step only. Other services keep AIManager.DEFAULT_MODEL.
BADGE_LINE_MODEL = "gpt-4.1-2025-04-14"
PROMPT_VERSION = "2026-12-11"
BADGE_LINE_PROMPT = _load_prompt("badge_lines.md")
# One retry means two attempts. The shared wrapper still defaults to five.
BADGE_LINE_MAX_TRIES = 2
SPOKEN_WORD_CAP = 22
DETAIL_WORD_CAP = 7
SHORT_TEXT_WORDS = 8
_FUNCTION_WORDS = frozenset(
	"""
	a an the
	i me my mine you your yours we our ours us
	he him his she her hers it its they them their theirs
	and or but nor so if then than
	to of in on at by for with from into over after before about during
	as is was were be been being am are
	do did does doing done
	have has had having
	this that these those
	not no just also very too even
	up down out off
	when while where which who what how why
	any some each every all other both one ones own
	more most much many
	""".split()
)


class BadgeLineDraft(BaseModel):
	badge: str = Field(description="Badge name exactly as given")
	support: Literal["solid", "thin"] = Field(
		description="solid when their words clearly show the skill, thin when the support is only slight",
	)
	what_you_did: str = Field(description="Second person. One or two sentences using only what they said")
	how_you_can_say_it: str = Field(
		description="One spoken sentence of 22 words or fewer. The phrase after 'like when I' is at most 7 words. Start with 'I can' when solid, or 'I'm starting to' when thin or when their message is under 8 words",
	)


class BadgeLinesOutput(BaseModel):
	no_action: bool = Field(
		description="True only when what they said describes no action at all",
	)
	lines: list[BadgeLineDraft] = Field(default_factory=list)


def _badge_rows(event_id: str) -> list[dict]:
	logs = frappe.get_all(
		"Energy Point Log",
		filters={
			"type": "Auto",
			"reverted": 0,
			"reference_doctype": "Events",
			"reference_name": event_id,
		},
		fields=["badge", "reason", "microskill"],
		order_by="creation asc",
	)
	rows = []
	seen = set()
	microskill_ids = set()
	for log in logs:
		badge = (log.get("badge") or "").strip()
		if not badge or badge in seen:
			continue
		seen.add(badge)
		microskill = (log.get("microskill") or "").strip()
		if microskill:
			microskill_ids.add(microskill)
		rows.append(
			{
				"badge": badge,
				"reason": (log.get("reason") or "").strip(),
				"microskill": microskill,
				"definition": "",
			}
		)
	if microskill_ids:
		definitions = {
			row.name: (row.description or "").strip()
			for row in frappe.get_all(
				"Microskill",
				filters={"name": ["in", list(microskill_ids)]},
				fields=["name", "description"],
			)
		}
		for row in rows:
			row["definition"] = definitions.get(row["microskill"], "")
	return rows


def _stored_rows(event_id: str) -> list[dict]:
	return frappe.get_all(
		"Action Badge Line",
		filters={"event": event_id},
		fields=["name", "badge", "what_you_did", "how_you_can_say_it", "source_reason"],
	)


def _own_words(event_id: str) -> str:
	"""The person's own message. Submission first, then user chat turns."""
	for row in frappe.get_all(
		"Action Submission",
		filters={"event_id": event_id},
		fields=["raw_text"],
		order_by="creation desc",
		limit=5,
	):
		text = (row.raw_text or "").strip()
		if text:
			return text
	turns = frappe.db.sql(
		"""
		SELECT content
		FROM "tabChat History"
		WHERE event_id = %s AND lower(role) = 'user'
		ORDER BY sequence_number asc, creation asc
		""",
		(event_id,),
		as_dict=True,
	)
	parts = [(row.content or "").strip() for row in turns if (row.content or "").strip()]
	return "\n".join(parts)


def _is_current(event_id: str, badges: list[dict]) -> bool:
	stored = {row.badge: row for row in _stored_rows(event_id)}
	if set(stored) != {item["badge"] for item in badges}:
		return False
	for item in badges:
		row = stored[item["badge"]]
		if (row.source_reason or "") != (item.get("reason") or ""):
			return False
		if not (row.what_you_did or "").strip() or not (row.how_you_can_say_it or "").strip():
			return False
	return True


def _strip_quotes(text: str) -> str:
	value = (text or "").strip()
	if len(value) >= 2 and value[0] in "\"'“”" and value[-1] in "\"'“”":
		return value[1:-1].strip()
	return value


def _word_count(text: str) -> int:
	return len((text or "").split())


def _short_text(raw_text: str) -> bool:
	return _word_count(raw_text) < SHORT_TEXT_WORDS


def _user_content(raw_text: str, badges: list[dict], problems: list[str] | None = None) -> str:
	lines = [
		"What the person said:",
		raw_text,
		"",
		"Badges already awarded. The note under each badge is only why it was selected.",
	]
	if _short_text(raw_text):
		lines.append(
			"If this is a real action, it is under 8 words: set every badge to thin and start every spoken line with \"I'm starting to\". "
			"If it describes no action at all, such as a message that is only \"Test\", set no_action to true and return no lines."
		)
	for item in badges:
		lines.append(f"- {item['badge']}")
		lines.append(f"  Skill definition: {item.get('definition') or 'No definition was stored.'}")
		lines.append(f"  Why this badge was selected: {item.get('reason') or 'No summary was stored.'}")
	if problems:
		lines.append("")
		lines.append("The last attempt failed these checks. Fix only these and keep a pair for every badge.")
		lines.append("Shorten the detail after \"like when I\" to at most 7 words. Do not copy their whole sentence.")
		lines.extend(f"- {problem}" for problem in problems)
	return "\n".join(lines)


async def _request_lines(raw_text: str, badges: list[dict], model: str | None = None, problems: list[str] | None = None) -> BadgeLinesOutput:
	return await run_llm_responses_with_instructor(
		input=[
			{"role": "system", "content": BADGE_LINE_PROMPT},
			{"role": "user", "content": _user_content(raw_text, badges, problems)},
		],
		response_model=BadgeLinesOutput,
		model=model or BADGE_LINE_MODEL,
		max_tries=BADGE_LINE_MAX_TRIES,
		log_usage=True,
	)


def _upsert_line(event_id: str, badge: str, what_you_did: str, how_you_can_say_it: str, reason: str, support: str):
	existing = frappe.db.get_value("Action Badge Line", {"event": event_id, "badge": badge}, "name")
	values = {
		"what_you_did": what_you_did,
		"how_you_can_say_it": how_you_can_say_it,
		"source_reason": reason,
		"support": support if support in ("solid", "thin") else "thin",
		"prompt_version": PROMPT_VERSION,
	}
	if existing:
		doc = frappe.get_doc("Action Badge Line", existing)
		doc.update(values)
	else:
		doc = frappe.get_doc(
			{
				"doctype": "Action Badge Line",
				"event": event_id,
				"badge": badge,
				**values,
			}
		)
	doc.flags.ignore_permissions = True
	doc.save() if existing else doc.insert()


def _tokens(text: str) -> list[str]:
	words = []
	for token in re.findall(r"[A-Za-z0-9']+", text or ""):
		word = token.lower().replace("'", "")
		if word:
			words.append(word)
	return words


def _stem(word: str) -> str:
	if len(word) <= 3:
		return word
	for suffix in ("ing", "ed", "es", "s"):
		if word.endswith(suffix) and len(word) - len(suffix) >= 3:
			return word[: -len(suffix)]
	return word


def _edit_distance(left: str, right: str) -> int:
	if abs(len(left) - len(right)) > 2:
		return 3
	previous = list(range(len(right) + 1))
	for i, char in enumerate(left, 1):
		current = [i]
		for j, other in enumerate(right, 1):
			current.append(
				min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (char != other))
			)
		previous = current
	return previous[-1]


def _raw_vocabulary(raw_text: str) -> tuple[set[str], list[str]]:
	stems = set()
	surfaces = []
	for word in _tokens(raw_text):
		if word in _FUNCTION_WORDS or word.isdigit():
			continue
		surfaces.append(word)
		stems.add(_stem(word))
	return stems, surfaces


def _word_allowed(word: str, stems: set[str], surfaces: list[str]) -> bool:
	stem = _stem(word)
	if stem in stems or word in surfaces:
		return True
	if len(word) < 5:
		return False
	for known in surfaces:
		if _edit_distance(word, known) <= 2 or _edit_distance(stem, _stem(known)) <= 2:
			return True
	return False


def _rejected_words(what: str, say: str, raw_text: str) -> list[str]:
	"""Content words in What you did and the spoken detail that are not in the raw text."""
	stems, surfaces = _raw_vocabulary(raw_text)
	detail = _detail_phrase(say) or ""
	rejected = []
	seen = set()
	for word in _tokens(f"{what} {detail}"):
		if word in _FUNCTION_WORDS or word.isdigit() or word in seen:
			continue
		seen.add(word)
		if not _word_allowed(word, stems, surfaces):
			rejected.append(word)
	raw_numbers = set(re.findall(r"\d+", raw_text or ""))
	for number in re.findall(r"\d+", f"{what} {say}"):
		if number not in raw_numbers and number not in seen:
			seen.add(number)
			rejected.append(number)
	return rejected


def _detail_phrase(say: str) -> str | None:
	match = re.search(r"like when I\s+(.+)$", say, re.IGNORECASE)
	if not match:
		return None
	return match.group(1).strip().rstrip(".")


def _as_starting_to(say: str) -> str | None:
	if re.match(r"^i can\b", say, re.IGNORECASE):
		return re.sub(r"^i can\b", "I'm starting to", say, count=1, flags=re.IGNORECASE)
	if re.match(r"^i['’]m starting to\b", say, re.IGNORECASE):
		return say
	return None


def _shape_pair(item: dict, draft: BadgeLineDraft, raw_text: str) -> tuple[dict | None, str | None]:
	"""Return a pair and a validation problem. A problem means the pair is not accepted."""
	what = _strip_quotes(draft.what_you_did or "")
	say = _strip_quotes(draft.how_you_can_say_it or "")
	if not what or not say:
		return None, f"{item['badge']}: both lines are required"
	support = (draft.support or "").strip().casefold()
	if _short_text(raw_text):
		support = "thin"
	elif support not in ("solid", "thin"):
		support = ""
	problem = None
	if support == "thin":
		shaped = _as_starting_to(say)
		if not shaped:
			problem = f"{item['badge']}: the spoken line must start with I'm starting to"
		else:
			say = shaped
	detail = _detail_phrase(say) if problem is None else None
	if problem is None and detail is None:
		problem = f"{item['badge']}: the spoken line must include 'like when I' followed by at most {DETAIL_WORD_CAP} words"
	if problem is None and _word_count(detail or "") > DETAIL_WORD_CAP:
		problem = (
			f"{item['badge']}: the detail after 'like when I' must be at most {DETAIL_WORD_CAP} words. "
			"Shorten that detail to at most 7 words."
		)
	if problem is None and _word_count(say) > SPOKEN_WORD_CAP:
		problem = (
			f"{item['badge']}: the spoken line must be {SPOKEN_WORD_CAP} words or fewer. "
			"Shorten the detail after 'like when I' to at most 7 words."
		)
	rejected = _rejected_words(what, say, raw_text)
	# Extra words used to drop the pair. A valid action keeps the lines and is marked thin.
	if rejected:
		support = "thin"
	return {
		**item,
		"what_you_did": what,
		"how_you_can_say_it": say,
		"support": support,
		"rejected_words": rejected,
	}, problem


def _pairs_by_badge(badges: list[dict], result: BadgeLinesOutput, raw_text: str) -> tuple[dict[str, dict], dict[str, dict], list[str]]:
	drafts = {(line.badge or "").strip().casefold(): line for line in result.lines or []}
	accepted = {}
	rejected = {}
	problems = []
	for item in badges:
		draft = drafts.get(item["badge"].casefold())
		if not draft:
			problems.append(f"{item['badge']}: both lines are required")
			continue
		pair, problem = _shape_pair(item, draft, raw_text)
		if problem or not pair:
			problems.append(problem or f"{item['badge']}: both lines are required")
			if pair:
				rejected[item["badge"]] = pair
			continue
		accepted[item["badge"]] = pair
	return accepted, rejected, problems


def _keep_written_pairs(found: dict, written: dict) -> None:
	"""Store a pair the model wrote, even when the shape check still failed."""
	for badge, pair in written.items():
		if badge in found:
			continue
		what = (pair.get("what_you_did") or "").strip()
		say = (pair.get("how_you_can_say_it") or "").strip()
		if not what or not say:
			continue
		pair["support"] = "thin"
		found[badge] = pair


def _add_usage(total, latest) -> tuple[int | None, int | None]:
	if not latest or (latest[0] is None and latest[1] is None):
		return total
	if total is None or (total[0] is None and total[1] is None):
		return latest
	return ((total[0] or 0) + (latest[0] or 0), (total[1] or 0) + (latest[1] or 0))


def _preview_payload(event_id: str, title: str, raw_text: str, badges: list[dict], usage, *, no_raw_text: bool = False, no_action: bool = False, calls: int = 0) -> dict:
	input_tokens, output_tokens = usage if usage else (None, None)
	return {
		"event_id": event_id,
		"title": title,
		"raw_text": raw_text or "",
		"no_raw_text": no_raw_text,
		"no_action": no_action,
		"model": "",
		"calls": calls,
		"input_tokens": input_tokens,
		"output_tokens": output_tokens,
		"badges": [
			{
				"badge": item["badge"],
				"definition": item.get("definition") or "",
				"summary": item.get("reason") or "",
				"what_you_did": item.get("what_you_did") or "",
				"how_you_can_say_it": item.get("how_you_can_say_it") or "",
				"support": item.get("support") or "",
				"failed": bool(item.get("failed")),
				"first_rejected": item.get("first_rejected") or [],
				"rejected_words": item.get("rejected_words") or [],
			}
			for item in badges
		],
	}


def generate_badge_lines(event_id: str, force: bool = False, save: bool = True, model: str | None = None):
	"""Write one pair per badge. save=False returns the lines and writes nothing."""
	if not event_id or not frappe.db.exists("Events", event_id):
		frappe.throw(_("Event not found"), frappe.DoesNotExistError)

	event = frappe.db.get_value("Events", event_id, ["title"], as_dict=True) or {}
	title = event.get("title") or ""
	badges = _badge_rows(event_id)
	raw_text = _own_words(event_id)
	if not badges or not raw_text:
		if save:
			return "empty"
		return _preview_payload(event_id, title, raw_text, badges, None, no_raw_text=not raw_text)
	if save and not force and _is_current(event_id, badges):
		return "skipped"

	result = asyncio.run(_request_lines(raw_text, badges, model=model))
	usage = _token_counts(result)
	calls = 1
	if result.no_action:
		if save:
			return "empty"
		payload = _preview_payload(event_id, title, raw_text, badges, usage, no_action=True, calls=calls)
		payload["model"] = model or BADGE_LINE_MODEL
		return payload

	found, rejected, problems = _pairs_by_badge(badges, result, raw_text)
	written = dict(rejected)
	first_rejected = {
		badge: pair.get("rejected_words") or []
		for badge, pair in rejected.items()
	}
	if problems:
		second = asyncio.run(_request_lines(raw_text, badges, model=model, problems=problems))
		usage = _add_usage(usage, _token_counts(second))
		calls = 2
		if not second.no_action:
			found2, rejected2, _problems2 = _pairs_by_badge(badges, second, raw_text)
			for badge, pair in found2.items():
				found.setdefault(badge, pair)
			written.update(rejected2)
	_keep_written_pairs(found, written)

	if save and not found:
		frappe.throw(_("Model returned no badge lines"), frappe.ValidationError)

	if save:
		for item in found.values():
			_upsert_line(
				event_id,
				item["badge"],
				item["what_you_did"],
				item["how_you_can_say_it"],
				item["reason"],
				item.get("support") or "",
			)
		awarded = {item["badge"] for item in badges}
		for row in _stored_rows(event_id):
			if row.badge not in awarded:
				frappe.delete_doc("Action Badge Line", row.name, ignore_permissions=True)
		missed = [item["badge"] for item in badges if item["badge"] not in found]
		if missed:
			frappe.log_error(
				title=f"Badge lines missing for {event_id}",
				message="No lines were saved for: " + ", ".join(missed),
			)
		return "generated"

	preview_badges = []
	for item in badges:
		draft = found.get(item["badge"])
		if draft:
			preview_badges.append({
				**draft,
				"failed": False,
				"first_rejected": first_rejected.get(item["badge"]) or [],
				"rejected_words": draft.get("rejected_words") or [],
			})
			continue
		failed = rejected.get(item["badge"]) or {}
		preview_badges.append(
			{
				**item,
				"what_you_did": "",
				"how_you_can_say_it": "",
				"support": "",
				"failed": True,
				"first_rejected": first_rejected.get(item["badge"]) or [],
				"rejected_words": failed.get("rejected_words") or [],
			}
		)
	payload = _preview_payload(event_id, title, raw_text, preview_badges, usage, calls=calls)
	payload["model"] = model or BADGE_LINE_MODEL
	return payload


def _instant_enabled() -> bool:
	"""Site config badge_lines_instant. Missing or 0 leaves create_events unchanged."""
	try:
		value = frappe.get_site_config(cached=False).get("badge_lines_instant")
	except Exception:
		value = frappe.conf.get("badge_lines_instant")
	return bool(cint(value))


def _badge_lines_lock_key(event_id: str) -> str:
	return f"badge_lines_enqueue_{event_id}"


def _badge_lines_follow_up_key(event_id: str) -> str:
	return f"badge_lines_followup_{event_id}"


def _try_acquire_badge_lines_lock(event_id: str, expires_in_sec: int = 600) -> bool:
	"""One in-flight job per event. Separate key from the badge notification lock."""
	cache = frappe.cache()
	redis_key = cache.make_key(_badge_lines_lock_key(event_id))
	try:
		return bool(cache.set(redis_key, b"1", nx=True, ex=expires_in_sec))
	except Exception:
		locks = getattr(frappe.local, "_badge_lines_locks", None)
		if locks is None:
			locks = frappe.local._badge_lines_locks = set()
		if event_id in locks:
			return False
		locks.add(event_id)
		return True


def _release_badge_lines_lock(event_id: str) -> None:
	if not event_id:
		return
	cache = frappe.cache()
	try:
		cache.delete(cache.make_key(_badge_lines_lock_key(event_id)))
	except Exception:
		pass
	locks = getattr(frappe.local, "_badge_lines_locks", None)
	if locks is not None:
		locks.discard(event_id)


def _mark_badge_lines_follow_up(event_id: str) -> None:
	cache = frappe.cache()
	try:
		cache.set(cache.make_key(_badge_lines_follow_up_key(event_id)), b"1", ex=600)
	except Exception:
		pending = getattr(frappe.local, "_badge_lines_followups", None)
		if pending is None:
			pending = frappe.local._badge_lines_followups = set()
		pending.add(event_id)


def _take_badge_lines_follow_up(event_id: str) -> bool:
	pending = getattr(frappe.local, "_badge_lines_followups", None)
	local_hit = False
	if pending is not None and event_id in pending:
		pending.discard(event_id)
		local_hit = True
	cache = frappe.cache()
	try:
		key = cache.make_key(_badge_lines_follow_up_key(event_id))
		if cache.get(key):
			cache.delete(key)
			return True
	except Exception:
		pass
	return local_hit


def _badge_lines_job_status(event_id: str):
	try:
		from frappe.utils.background_jobs import get_job_status

		return get_job_status(f"badge_lines::{event_id}")
	except Exception:
		return None


def queue_badge_lines(event_id: str) -> None:
	"""Queue one job after this request commits. Never raises into create_events."""
	try:
		if not _instant_enabled() or not event_id:
			return
		from rq.job import JobStatus

		status = _badge_lines_job_status(event_id)
		if status == JobStatus.QUEUED:
			return
		if status == JobStatus.STARTED:
			_mark_badge_lines_follow_up(event_id)
			return
		if not _try_acquire_badge_lines_lock(event_id):
			_mark_badge_lines_follow_up(event_id)
			return
		# Same hook as enqueue_after_commit=True: the worker is told only after this
		# commit. The Redis call is caught so a queue failure cannot fail the response.
		frappe.db.after_commit.add(lambda event_id=event_id: _enqueue_badge_lines_job(event_id))
	except Exception:
		_release_badge_lines_lock(event_id)
		frappe.log_error(title=f"Badge lines queue failed for {event_id}", message=frappe.get_traceback())


def _enqueue_badge_lines_job(event_id: str) -> None:
	"""Redis enqueue. Runs only after commit, and never raises."""
	try:
		frappe.enqueue(
			"solve_ninja.services.badge_lines.generate_badge_lines_for_event",
			queue="long",
			timeout=300,
			job_id=f"badge_lines::{event_id}",
			deduplicate=True,
			event_id=event_id,
		)
		frappe.logger("badge_lines").info(f"queued badge lines for {event_id} at {now_datetime()}")
	except Exception:
		_release_badge_lines_lock(event_id)
		try:
			frappe.log_error(title=f"Badge lines queue failed for {event_id}", message=frappe.get_traceback())
		except Exception:
			pass


def generate_badge_lines_for_event(event_id: str) -> str:
	"""Worker entry. Skips the model when lines are already current. Never raises."""
	status = "failed"
	try:
		status = generate_badge_lines(event_id) or "empty"
		if _take_badge_lines_follow_up(event_id):
			follow_up = generate_badge_lines(event_id) or status
			if follow_up != "skipped":
				status = follow_up
		frappe.logger("badge_lines").info(f"badge lines {status} for {event_id} at {now_datetime()}")
		return status
	except Exception:
		frappe.log_error(title=f"Badge lines failed for {event_id}", message=frappe.get_traceback())
		return "failed"
	finally:
		_release_badge_lines_lock(event_id)


def _events_since(since_days: int, limit: int) -> list[dict]:
	cutoff = add_days(now_datetime(), -since_days)
	return frappe.db.sql(
		"""
		SELECT e.name
		FROM "tabEvents" e
		WHERE e.creation >= %s
			AND EXISTS (
				SELECT 1
				FROM "tabEnergy Point Log" l
				WHERE l.reference_doctype = 'Events'
					AND l.reference_name = e.name
					AND l.type = 'Auto'
					AND COALESCE(l.reverted, 0) = 0
					AND COALESCE(TRIM(l.badge), '') <> ''
			)
		ORDER BY e.creation DESC
		LIMIT %s
		""",
		(cutoff, limit),
		as_dict=True,
	)


def backfill_badge_lines(since_days: int = 30, limit: int = 100) -> dict[str, Any]:
	"""Generate lines for recent actions that have badges. Skips rows already current."""
	since_days = cint(since_days) or 30
	limit = cint(limit) or 100
	counts = {"considered": 0, "generated": 0, "skipped": 0, "empty": 0, "failed": 0}
	failed = []
	for row in _events_since(since_days, limit):
		counts["considered"] += 1
		try:
			status = generate_badge_lines(row.name)
			counts[status] = counts.get(status, 0) + 1
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			counts["failed"] += 1
			failed.append(row.name)
			frappe.log_error(title=f"Badge lines failed for {row.name}", message=frappe.get_traceback())
	counts["failed_events"] = failed
	return counts


def _new_events_without_lines(limit: int = 25) -> list[dict]:
	"""Actions from the last two hours that have the person's words and no lines yet."""
	cutoff = add_to_date(now_datetime(), hours=-2)
	return frappe.db.sql(
		"""
		SELECT e.name
		FROM "tabEvents" e
		WHERE e.creation >= %s
			AND EXISTS (
				SELECT 1
				FROM "tabEnergy Point Log" l
				WHERE l.reference_doctype = 'Events'
					AND l.reference_name = e.name
					AND l.type = 'Auto'
					AND COALESCE(l.reverted, 0) = 0
					AND COALESCE(TRIM(l.badge), '') <> ''
			)
			AND NOT EXISTS (
				SELECT 1 FROM "tabAction Badge Line" b WHERE b.event = e.name
			)
			AND (
				EXISTS (
					SELECT 1 FROM "tabAction Submission" s
					WHERE s.event_id = e.name AND COALESCE(TRIM(s.raw_text), '') <> ''
				)
				OR EXISTS (
					SELECT 1 FROM "tabChat History" c
					WHERE c.event_id = e.name
						AND lower(c.role) = 'user'
						AND COALESCE(TRIM(c.content), '') <> ''
				)
			)
		ORDER BY e.creation DESC
		LIMIT %s
		""",
		(cutoff, limit),
		as_dict=True,
	)


def generate_pending_badge_lines():
	"""Hourly catch-up for new actions only. Does not backfill older actions."""
	counts = {"considered": 0, "generated": 0, "skipped": 0, "empty": 0, "failed": 0}
	failed = []
	for row in _new_events_without_lines():
		counts["considered"] += 1
		try:
			status = generate_badge_lines(row.name)
			counts[status] = counts.get(status, 0) + 1
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			counts["failed"] += 1
			failed.append(row.name)
			frappe.log_error(title=f"Badge lines failed for {row.name}", message=frappe.get_traceback())
	counts["failed_events"] = failed
	return counts


def preview_badge_lines(event_ids, model: str | None = None) -> list[dict]:
	"""Return lines for these actions. Writes nothing."""
	if isinstance(event_ids, str):
		event_ids = frappe.parse_json(event_ids)
	previews = []
	for event_id in event_ids or []:
		try:
			previews.append(generate_badge_lines(event_id, save=False, model=model))
		except Exception:
			previews.append({"event_id": event_id, "model": model or BADGE_LINE_MODEL, "error": frappe.get_traceback()})
	return previews


def preview_sample_badge_lines(limit: int = 15) -> list[dict]:
	"""Call the model for real actions and return the lines. Writes nothing."""
	limit = min(max(cint(limit) or 15, 1), 15)
	short = frappe.db.sql(
		"""
		SELECT e.name
		FROM "tabEvents" e
		INNER JOIN "tabEnergy Point Log" l
			ON l.reference_doctype = 'Events'
			AND l.reference_name = e.name
			AND l.type = 'Auto'
			AND COALESCE(l.reverted, 0) = 0
			AND COALESCE(TRIM(l.badge), '') <> ''
		GROUP BY e.name
		HAVING MIN(LENGTH(COALESCE(l.reason, ''))) < 80
		ORDER BY MIN(LENGTH(COALESCE(l.reason, ''))) ASC
		LIMIT 5
		""",
		as_dict=True,
	)
	recent = frappe.db.sql(
		"""
		SELECT e.name
		FROM "tabEvents" e
		WHERE EXISTS (
			SELECT 1
			FROM "tabEnergy Point Log" l
			WHERE l.reference_doctype = 'Events'
				AND l.reference_name = e.name
				AND l.type = 'Auto'
				AND COALESCE(l.reverted, 0) = 0
				AND COALESCE(TRIM(l.badge), '') <> ''
		)
		ORDER BY e.creation DESC
		LIMIT %s
		""",
		(limit,),
		as_dict=True,
	)
	event_ids = []
	for row in list(short) + list(recent):
		if row.name not in event_ids:
			event_ids.append(row.name)
		if len(event_ids) >= limit:
			break

	previews = []
	for event_id in event_ids:
		try:
			previews.append(generate_badge_lines(event_id, save=False))
		except Exception:
			previews.append({"event_id": event_id, "error": frappe.get_traceback()})
	return previews
