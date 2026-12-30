import json
from typing import Literal
from uuid import uuid4

import frappe
import requests
from frappe.utils import add_to_date, now_datetime
from openai import OpenAI
from pydantic import BaseModel, Field

JOB_PATH = "solve_ninja.api.single_message_action"
DEFAULT_COMPLETENESS_MODEL = "gpt-4.1-2025-04-14"
REQUIRED_DETAILS = ["what"]  # add "impact" later if it becomes mandatory
MAX_HOURS = 150
HOURS_UNITS = ("hours", "minutes")
DUPLICATE_WINDOW_MINUTES = 10
RECORDED_MESSAGE = "Your action has been recorded! We are adding the skills you showed to your portfolio."

ASSESSMENT_PROMPT = """You review a message from a young person describing an action they took to solve a local civic problem.
Decide each field strictly from what is written. Never assume details that are not stated.

- is_action: true only if they describe something they have ALREADY done. Plans, intentions, questions, greetings, complaints without any action, or unrelated text are false.
- has_what: true only if the SPECIFIC activity can be identified, e.g. "cleaned the drain near my school", "reported a broken streetlight to the ward office", "held a session on waste segregation for 20 students". Generic labels such as "community work", "social service", "helped people", "did an activity" are false.
- has_impact: they mention a result, outcome, or change caused by the action.
- has_how: they describe how they did it (steps, method, tools, process).
- has_with_whom: they mention who they did it with or for, or that they did it alone.

missing_details must list every one of "what", "impact", "how", "with_whom" whose field is false.

The message may be in any Indian language or in English, possibly written in Latin script."""


class Assessment(BaseModel):
	reasoning: str = Field(description="One or two sentences explaining the decision")
	is_action: bool
	has_what: bool
	has_impact: bool
	has_how: bool
	has_with_whom: bool
	missing_details: list[Literal["what", "impact", "how", "with_whom"]]


def _openai():
	api_key = frappe.conf.get("openai_api_key")
	if not api_key:
		raise ValueError("Missing OpenAI API key. Set `openai_api_key` in your site config.")
	return OpenAI(api_key=api_key)


def assess_message(text: str) -> Assessment:
	response = _openai().responses.parse(
		model=frappe.conf.get("single_message_completeness_model") or DEFAULT_COMPLETENESS_MODEL,
		input=[
			{"role": "system", "content": ASSESSMENT_PROMPT},
			{"role": "user", "content": text},
		],
		text_format=Assessment,
		temperature=0,
	)
	return response.output_parsed


def completeness_from(missing: list[str]) -> str:
	return "Incomplete" if any(d in missing for d in REQUIRED_DETAILS) else "Complete"


def _cmp(method, path, json_body=None, params=None, timeout=60):
	base_url = frappe.conf.get("cmp_backend_base_url")
	if not base_url:
		raise ValueError("Missing CMP URL. Set `cmp_backend_base_url` in your site config.")
	response = requests.request(
		method, base_url.rstrip("/") + path, json=json_body, params=params, timeout=timeout
	)
	if response.status_code >= 400:
		raise Exception(f"CMP {method} {path} failed: {response.status_code} {response.text[:500]}")
	return response.json() if response.content else None


def _save(doc, **fields):
	doc.db_set(fields)
	frappe.db.commit()


def _enqueue_processing(submission_name, enqueue_after_commit=False):
	return frappe.enqueue(
		f"{JOB_PATH}.process_submission",
		queue="long",
		timeout=900,
		job_id=f"action_submission::{submission_name}",
		deduplicate=True,
		enqueue_after_commit=enqueue_after_commit,
		submission_name=submission_name,
	)


def _enqueue_assess_and_process(submission_name, enqueue_after_commit=False):
	"""Background path for Glific: assess (and resolve remote photo) then process."""
	return frappe.enqueue(
		f"{JOB_PATH}.assess_and_process_submission",
		queue="long",
		timeout=900,
		job_id=f"action_submission::{submission_name}",
		deduplicate=True,
		enqueue_after_commit=enqueue_after_commit,
		submission_name=submission_name,
	)


def _validate_hours(hours_value, hours_unit):
	unit = (hours_unit or "hours").strip().lower()
	if unit not in HOURS_UNITS:
		frappe.throw("Time unit must be hours or minutes.")

	try:
		value = float(hours_value)
	except (TypeError, ValueError):
		value = 0
	if value <= 0:
		frappe.throw("Please tell us how much time you spent on this action.")
	if unit == "minutes" and value != int(value):
		frappe.throw("Enter a whole number of minutes (1 or more).")

	hours_equivalent = value / 60 if unit == "minutes" else value
	if hours_equivalent > MAX_HOURS:
		frappe.throw(f"Time invested cannot exceed {MAX_HOURS} hours ({MAX_HOURS * 60} minutes).")
	return value, unit


def _validate_own_file(file_url, user, label):
	if not file_url:
		return None
	file = frappe.db.get_value("File", {"file_url": file_url}, ["owner", "is_private"], as_dict=True)
	if not file or (file.is_private and file.owner != user):
		frappe.throw(f"The {label} could not be found. Please upload it again.")
	return file_url


def normalize_text(text):
	return " ".join((text or "").split()).lower()


def _find_recent_duplicate(user, text):
	"""Same user, same message within the window: a double submit, not a new action."""
	target = normalize_text(text)
	recent = frappe.get_all(
		"Action Submission",
		filters={
			"user": user,
			"creation": (">=", add_to_date(now_datetime(), minutes=-DUPLICATE_WINDOW_MINUTES)),
			# "Not an Action" records are never processed, so they can't stand in for a new submission.
			"status": ("!=", "Not an Action"),
		},
		fields=["name", "raw_text", "action_completeness", "missing_details", "status"],
		order_by="creation desc",
	)
	return next((row for row in recent if normalize_text(row.raw_text) == target), None)


def _recorded_response(submission_name, completeness, missing_details):
	return {
		"recorded": True,
		"submission": submission_name,
		"action_completeness": completeness,
		"missing_details": missing_details,
		"message": RECORDED_MESSAGE,
	}


def _profile_url_for_user(user_name):
	username = frappe.db.get_value("User", user_name, "username")
	if not username:
		return frappe.utils.get_url("/user-profile")
	base = (frappe.conf.get("cmp_base_url") or "").rstrip("/")
	if base:
		return f"{base}/user-profile/{username}"
	return frappe.utils.get_url(f"/user-profile/{username}")


def _events_url():
	base = (frappe.conf.get("cmp_base_url") or "").rstrip("/")
	if base:
		return f"{base}/events"
	return frappe.utils.get_url("/events")


def _hours_as_hours(hours_value, hours_unit):
	value = float(hours_value or 0)
	if (hours_unit or "hours") == "minutes":
		return value / 60
	return value


def _parse_skills(skills_json):
	"""Normalize Action Submission.skills JSON into [{label, response}, ...]."""
	skills = frappe.parse_json(skills_json) or []
	parsed = []
	for skill in skills:
		if isinstance(skill, dict):
			label = skill.get("label") or skill.get("name")
			if not label:
				continue
			parsed.append({"label": str(label), "response": (skill.get("response") or "").strip()})
		elif skill:
			parsed.append({"label": str(skill), "response": ""})
	return parsed


def _skill_labels(skills_json):
	return [s["label"] for s in _parse_skills(skills_json)]


def _skills_message_block(skills_json):
	"""WhatsApp-friendly 'What this built' lines: skill — short why."""
	parsed = _parse_skills(skills_json)
	if not parsed:
		return "What this built\n• —"
	lines = ["What this built"]
	for skill in parsed:
		if skill["response"]:
			lines.append(f"• {skill['label']} — {skill['response']}")
		else:
			lines.append(f"• {skill['label']}")
	return "\n".join(lines)


def _glific_resume_payload(submission):
	"""Fields Glific Wait-for-result can use for the post-Done summary + CTAs."""
	parsed_skills = _parse_skills(submission.skills)
	labels = [s["label"] for s in parsed_skills]
	hours = _hours_as_hours(submission.hours_value, submission.hours_unit)
	profile_url = _profile_url_for_user(submission.user)
	status = submission.status
	if status == "Done":
		message = (
			f"Your action is logged!\n\n"
			f"*{submission.action_title or 'Your action'}*\n"
			f"Hours: {hours:g}\n\n"
			f"{_skills_message_block(submission.skills)}\n\n"
			f"See it anytime:\n{profile_url}"
		)
	elif status == "Failed":
		message = (
			"We could not finish recording your action right now. "
			"Please try again in a bit, or check your profile later."
		)
	else:
		message = f"Your action status: {status}."

	return {
		"status": status,
		"submission": submission.name,
		"event_id": submission.event_id,
		"action_title": submission.action_title or "",
		"hours": hours,
		"hours_value": submission.hours_value,
		"hours_unit": submission.hours_unit or "hours",
		"skills": ", ".join(labels),
		"skills_list": labels,
		"skills_detail": parsed_skills,
		"profile_url": profile_url,
		"events_url": _events_url(),
		"action_completeness": submission.action_completeness,
		"message": message,
	}


def _attach_glific_resume_target(submission_name, glific_contact_id, glific_flow_id):
	contact_id = (glific_contact_id or "").strip() or None
	flow_id = (glific_flow_id or "").strip() or None
	if not contact_id or not flow_id:
		return False
	frappe.db.set_value(
		"Action Submission",
		submission_name,
		{"glific_contact_id": contact_id, "glific_flow_id": flow_id},
	)
	return True


def resume_glific_for_submission(submission_name):
	"""Resume the waiting Glific flow with a summary payload. No-ops if IDs missing."""
	submission = frappe.get_doc("Action Submission", submission_name)
	if not (submission.glific_contact_id and submission.glific_flow_id):
		return False
	try:
		glific_settings = frappe.get_doc("Glific Settings")
		glific_settings.resume_glific_flow(
			flow_id=submission.glific_flow_id,
			contact_id=submission.glific_contact_id,
			result=_glific_resume_payload(submission),
		)
		return True
	except Exception:
		frappe.log_error(
			title=f"Glific resume failed: {submission_name}",
			message=frappe.get_traceback(),
		)
		return False


def has_glific_resume_path(event_name=None, submission=None):
	"""True when chatbot SMA will resume Glific with a summary (needs contact + flow ids)."""
	if submission is not None:
		return bool(getattr(submission, "glific_contact_id", None) and getattr(submission, "glific_flow_id", None))
	if not event_name:
		return False
	row = frappe.db.get_value(
		"Action Submission",
		{"event_id": event_name},
		["glific_contact_id", "glific_flow_id"],
		as_dict=True,
	)
	return bool(row and row.glific_contact_id and row.glific_flow_id)


def is_single_message_action_event(event_name=None, submission=None):
	"""True for web Quick Add / chatbot SMA — in-channel summary replaces Momentum HSM."""
	if submission is not None:
		return True
	if not event_name:
		return False
	if frappe.db.exists("Action Submission", {"event_id": event_name}):
		return True
	# Events may be inserted before event_id is saved on the submission.
	user = frappe.db.get_value("Events", event_name, "user")
	if not user:
		return False
	recent = frappe.get_all(
		"Action Submission",
		filters={
			"user": user,
			"status": ("in", ["Pending", "Processing"]),
			"creation": (">=", add_to_date(now_datetime(), minutes=-30)),
		},
		fields=["event_id"],
		order_by="creation desc",
		limit=5,
	)
	for row in recent:
		if not row.event_id or row.event_id == event_name:
			return True
	return False


def record_action_for_user(
	user,
	text=None,
	hours_value=None,
	hours_unit="hours",
	photo_url=None,
	audio_file_url=None,
	*,
	validate_files=True,
	assess=True,
	glific_contact_id=None,
	glific_flow_id=None,
):
	"""Create an Action Submission for `user` and enqueue processing.

	Shared by the logged-in web API and the Glific guest API. When the caller
	has already saved the photo/audio File (e.g. downloaded a WhatsApp media
	URL), pass validate_files=False.

	When assess=False (Glific fast-ack), skip OpenAI in-request and enqueue
	assess_and_process_submission so the webhook can return immediately.

	Pass glific_contact_id + glific_flow_id for chatbot: on Done/Failed we resume
	that flow with a summary and skip Momentum HSM for the linked event.
	"""
	text = (text or "").strip()
	if not text:
		frappe.throw("Please describe the action you took.")

	hours_value, hours_unit = _validate_hours(hours_value, hours_unit)
	if validate_files:
		photo_url = _validate_own_file(photo_url, user, "photo")
		audio_file_url = _validate_own_file(audio_file_url, user, "voice recording")

	if not frappe.db.get_value("User", user, "username"):
		frappe.throw("Your account has no username yet. Please complete your profile first.")

	glific_contact_id = (glific_contact_id or "").strip() or None
	glific_flow_id = (glific_flow_id or "").strip() or None

	duplicate = _find_recent_duplicate(user, text)
	if duplicate:
		if glific_contact_id and glific_flow_id:
			_attach_glific_resume_target(duplicate.name, glific_contact_id, glific_flow_id)
			if duplicate.status in ("Done", "Failed"):
				resume_glific_for_submission(duplicate.name)
		return _recorded_response(
			duplicate.name, duplicate.action_completeness, json.loads(duplicate.missing_details or "[]")
		)

	assessment = None
	missing_details, completeness = [], "Incomplete"

	if assess:
		# Every submission is recorded; the assessment only labels it Complete/Incomplete.
		try:
			assessment = assess_message(text)
		except Exception:
			frappe.log_error(title="Single message action: assessment failed", message=frappe.get_traceback())

		if assessment is not None:
			missing_details = assessment.missing_details
			completeness = completeness_from(missing_details) if assessment.is_action else "Incomplete"

	submission = frappe.get_doc(
		{
			"doctype": "Action Submission",
			"user": user,
			"raw_text": text,
			"audio_file": audio_file_url,
			"photo_url": photo_url,
			"hours_value": hours_value,
			"hours_unit": hours_unit,
			"assessment": assessment.model_dump_json() if assessment else None,
			"missing_details": json.dumps(missing_details),
			"action_completeness": completeness,
			"status": "Pending",
			"last_completed_step": 0,
			"glific_contact_id": glific_contact_id,
			"glific_flow_id": glific_flow_id,
		}
	).insert(ignore_permissions=True)

	if assess:
		_enqueue_processing(submission.name, enqueue_after_commit=True)
	else:
		_enqueue_assess_and_process(submission.name, enqueue_after_commit=True)

	return _recorded_response(submission.name, completeness, missing_details)


def _ensure_local_photo(submission):
	"""Download a remote WhatsApp/http photo onto a site File before attach."""
	photo_url = (submission.photo_url or "").strip()
	if not photo_url:
		return
	if not (photo_url.startswith("http://") or photo_url.startswith("https://")):
		return

	from solve_ninja.services.events_manager import EventsManager

	file_doc = EventsManager._save_file_from_url(photo_url, None)
	_save(submission, photo_url=file_doc.file_url)
	submission.photo_url = file_doc.file_url


def _act_as_submission_user(submission):
	"""Glific jobs start as Guest. Write the action as the ninja already stored on the submission.

	Samaaja Events.before_insert rejects a Guest insert when that email already has an account.
	The inbound Glific request stays Guest; only the trusted background job may switch, and
	only to a real enabled user. Administrator is never used as the job identity.
	"""
	if frappe.session.user != "Guest":
		return
	user = (submission.user or "").strip()
	if not user or user in ("Guest", "Administrator"):
		return
	if not frappe.db.exists("User", user):
		return
	if not frappe.db.get_value("User", user, "enabled"):
		return
	frappe.set_user(user)


def assess_and_process_submission(submission_name):
	"""Background entry for Glific: resolve photo, assess text, then process_submission."""
	submission = frappe.get_doc("Action Submission", submission_name)
	if submission.status in ("Done", "Not an Action"):
		return

	_act_as_submission_user(submission)

	try:
		_ensure_local_photo(submission)
	except Exception:
		frappe.log_error(
			title=f"Single message action photo download failed: {submission_name}",
			message=frappe.get_traceback(),
		)

	assessment = None
	try:
		assessment = assess_message(submission.raw_text)
	except Exception:
		frappe.log_error(title="Single message action: assessment failed", message=frappe.get_traceback())

	if assessment is None:
		missing_details, completeness = [], "Incomplete"
	else:
		missing_details = assessment.missing_details
		completeness = completeness_from(missing_details) if assessment.is_action else "Incomplete"

	_save(
		submission,
		assessment=assessment.model_dump_json() if assessment else None,
		missing_details=json.dumps(missing_details),
		action_completeness=completeness,
	)

	process_submission(submission_name)


@frappe.whitelist(methods=["POST"])
def record_action(text=None, hours_value=None, hours_unit="hours", photo_url=None, audio_file_url=None):
	user = frappe.session.user
	if user == "Guest":
		frappe.throw("Login required", frappe.PermissionError)

	return record_action_for_user(
		user,
		text=text,
		hours_value=hours_value,
		hours_unit=hours_unit,
		photo_url=photo_url,
		audio_file_url=audio_file_url,
	)


PUBLISH_OVERRIDE_TURN = {
	"chain_of_thought": "Single-message submission: record the action as described.",
	"response": "Thanks, your action has been recorded.",
	"is_done": True,
	"create_action": True,
}


def _cmp_will_publish(ai_response):
	# Older CMP transcripts omit create_action; treat a missing flag as publishable, like the web chat does.
	if not isinstance(ai_response, dict) or "create_action" not in ai_response:
		return True
	return bool(ai_response.get("create_action"))


SETTINGS_DOCTYPE = "Solve Ninja Settings"


def _setting(fieldname):
	return bool(frappe.db.get_single_value(SETTINGS_DOCTYPE, fieldname))


def _extraction_engine(submission):
	"""CMP or Frappe, decided once when processing starts; retries keep the same engine."""
	if submission.extraction_engine:
		return submission.extraction_engine
	# Submissions that CMP already started before this setting existed finish with CMP.
	if (submission.last_completed_step or 0) > 0 or submission.event_id:
		engine = "CMP"
	else:
		engine = "Frappe" if _setting("use_frappe_action_extraction") else "CMP"
	_save(submission, extraction_engine=engine)
	return engine


def process_submission(submission_name):
	submission = frappe.get_doc("Action Submission", submission_name)
	if submission.status in ("Done", "Not an Action"):
		return

	_act_as_submission_user(submission)

	if _extraction_engine(submission) == "Frappe":
		return _process_submission_in_frappe(submission)

	user = frappe.get_doc("User", submission.user)
	username = user.username
	step = submission.last_completed_step or 0
	_save(submission, status="Processing")

	try:
		if step < 1:
			_cmp(
				"POST",
				"/get_or_create_user_by_email",
				{
					"email": user.email,
					"first_name": user.first_name or "",
					"last_name": user.last_name or "",
					"username": username,
				},
			)
			step = 1
			_save(submission, last_completed_step=step)

		if step < 2:
			# /actions is not idempotent, so never call it twice for one submission.
			if not submission.event_id:
				result = _cmp(
					"POST",
					"/actions",
					{"user_email": user.email, "user_message": submission.raw_text},
				)
				ai_response = result.get("ai_response") or {}
				submission.event_id = result["action"]["uuid"]
				submission.suggested_followup = ai_response.get("response")
				submission.cmp_declined = 0 if _cmp_will_publish(ai_response) else 1
				submission.language = ai_response.get("language")
			step = 2
			_save(
				submission,
				last_completed_step=step,
				event_id=submission.event_id,
				suggested_followup=submission.suggested_followup,
				cmp_declined=submission.cmp_declined,
				language=submission.language,
			)

		uuid = submission.event_id

		if step < 3:
			if submission.cmp_declined and not submission.publish_override_sent:
				# CMP's extraction requires create_action on the latest coach turn; we publish every action and
				# rely on action_completeness to flag vague ones.
				_cmp(
					"POST",
					f"/chat_messages/{uuid}",
					[
						{
							"role": "assistant",
							"content": json.dumps(
								{**PUBLISH_OVERRIDE_TURN, "language": submission.language or "english"}
							),
							"response_type": "text",
						}
					],
				)
				_save(submission, publish_override_sent=1)
			metadata = {}
			try:
				metadata = (
					_cmp("POST", "/ai/extract_action_metadata", params={"action_uuid": uuid}, timeout=180) or {}
				)
			except Exception:
				# CMP creates the event before refreshing the summary; only the summary may have failed.
				if not frappe.db.exists("Events", uuid):
					raise
			step = 3
			_save(
				submission,
				last_completed_step=step,
				action_title=metadata.get("action_title") or frappe.db.get_value("Events", uuid, "title"),
				skills=json.dumps(
					[
						{"label": s.get("label") or s.get("name"), "response": s.get("response")}
						for s in metadata.get("skills") or []
					],
					ensure_ascii=False,
				),
			)

		if step < 4:
			_cmp(
				"POST",
				f"/actions/{uuid}/hours_invested",
				{
					"time_invested_value": submission.hours_value,
					"time_invested_unit": submission.hours_unit or "hours",
				},
			)
			# Ensure Events has hours before Momentum HSM reads action_hours (CMP sync can lag).
			hours_on_event = (
				float(submission.hours_value) / 60
				if (submission.hours_unit or "hours") == "minutes"
				else float(submission.hours_value)
			)
			if frappe.db.exists("Events", uuid):
				frappe.db.set_value("Events", uuid, "hours_invested", hours_on_event)
			step = 4
			_save(submission, last_completed_step=step)
			# Quick Add + chatbot SMA show an in-channel summary; never send Momentum HSM here.

		if step < 5:
			_cmp("POST", f"/ai/profile_summary/{username}", timeout=120)
			step = 5
			_save(submission, last_completed_step=step)

		if step < 6:
			if submission.photo_url:
				_attach_photo(uuid, submission.photo_url)
			step = 6
			_save(submission, last_completed_step=step, status="Done", error=None)
			resume_glific_for_submission(submission_name)
	except Exception:
		_save(submission, status="Failed", error=frappe.get_traceback())
		frappe.log_error(title=f"Single message action failed: {submission_name}", message=frappe.get_traceback())
		resume_glific_for_submission(submission_name)
		raise


def _extract_in_frappe(submission, include_coach_reply=None):
	"""CMP's classification and skills, run in Frappe on the user's message.

	With "Include coach reply in extraction" on, the AI also sees CMP's coach reply (and the publish
	override when the coach declines), exactly as CMP builds the conversation today.
	"""
	from solve_ninja.services.action_extraction.extraction import get_coach_reply, run_extraction

	if include_coach_reply is None:
		include_coach_reply = _setting("include_coach_reply_in_extraction")
	chat_history = [{"role": "user", "content": submission.raw_text}]
	result = {"engine": "Frappe", "coach_reply": None}
	if include_coach_reply:
		coach_reply = get_coach_reply(chat_history).model_dump()
		result["coach_reply"] = coach_reply
		chat_history.append({"role": "assistant", "content": json.dumps(coach_reply)})
		if not _cmp_will_publish(coach_reply):
			chat_history.append(
				{
					"role": "assistant",
					"content": json.dumps({**PUBLISH_OVERRIDE_TURN, "language": coach_reply.get("language") or "english"}),
				}
			)
	result.update(run_extraction(chat_history))
	return result


def _process_submission_in_frappe(submission):
	"""Same outcome as the CMP path (Events + skills + hours + photo + summary), without calling CMP."""
	from solve_ninja.services.action_extraction.actions import create_action_event
	from solve_ninja.services.user.user_manager import queue_profile_summary

	user = frappe.get_doc("User", submission.user)
	_save(submission, status="Processing")

	try:
		if not submission.event_id:
			# Linked before the action exists, so the Events hooks know it is a single-message action
			# (see is_single_message_action_event).
			submission.event_id = str(uuid4())
			_save(submission, event_id=submission.event_id)
		event_id = submission.event_id

		# The AI output is saved before the action, so a retry never pays for the AI calls twice.
		extraction = frappe.parse_json(submission.extraction) if submission.extraction else None
		if not extraction:
			extraction = _extract_in_frappe(submission)
			coach_reply = extraction.get("coach_reply") or {}
			_save(
				submission,
				extraction=json.dumps(extraction, ensure_ascii=False),
				last_completed_step=3,
				action_title=extraction["action_title"],
				skills=json.dumps(
					[
						{"label": s.get("label") or s.get("name"), "response": s.get("response")}
						for s in extraction.get("skills") or []
					],
					ensure_ascii=False,
				),
				suggested_followup=coach_reply.get("response"),
				language=coach_reply.get("language"),
				cmp_declined=0 if not coach_reply or _cmp_will_publish(coach_reply) else 1,
			)

		if not frappe.db.exists("Events", event_id):
			create_action_event(
				event_id,
				user.email,
				extraction,
				extraction.get("skills") or [],
				_hours_as_hours(submission.hours_value, submission.hours_unit),
			)
			frappe.db.commit()
		_save(submission, last_completed_step=4)

		if submission.photo_url:
			_attach_photo(event_id, submission.photo_url)

		# Frappe's own summary, right away; the hourly job is the backup.
		try:
			queue_profile_summary(submission.user)
		except Exception:
			frappe.log_error(
				title=f"Profile summary could not be queued: {submission.name}", message=frappe.get_traceback()
			)

		_save(submission, last_completed_step=6, status="Done", error=None)
		resume_glific_for_submission(submission.name)
	except Exception:
		# Undo a half-saved action (for example the Events row without all its skills).
		frappe.db.rollback()
		_save(submission, status="Failed", error=frappe.get_traceback())
		frappe.log_error(title=f"Single message action failed: {submission.name}", message=frappe.get_traceback())
		resume_glific_for_submission(submission.name)
		raise


def _attach_photo(event_name, photo_url):
	frappe.db.set_value("Events", event_name, "attachment1", photo_url)
	file_name = frappe.db.get_value(
		"File", {"file_url": photo_url, "attached_to_name": ("is", "not set")}, "name"
	)
	if file_name:
		frappe.db.set_value(
			"File",
			file_name,
			{
				"attached_to_doctype": "Events",
				"attached_to_name": event_name,
				"attached_to_field": "attachment1",
			},
		)


@frappe.whitelist()
def get_submission_status(submission_name):
	submission = frappe.get_doc("Action Submission", submission_name)
	if submission.user != frappe.session.user and "System Manager" not in frappe.get_roles():
		frappe.throw("Not permitted", frappe.PermissionError)

	return {
		"status": submission.status,
		"event_id": submission.event_id,
		"action_title": submission.action_title,
		"skills": frappe.parse_json(submission.skills) or [],
		"action_completeness": submission.action_completeness,
		"missing_details": json.loads(submission.missing_details or "[]"),
		"suggested_followup": submission.suggested_followup,
	}


@frappe.whitelist(methods=["POST"])
def retry_submission(submission_name):
	frappe.only_for("System Manager")
	status = frappe.db.get_value("Action Submission", submission_name, "status")
	if status in ("Done", "Not an Action"):
		frappe.throw(f"Submission {submission_name} is {status} and does not need a retry.")
	if not _enqueue_processing(submission_name):
		return {"queued": False, "submission": submission_name, "message": "Already queued or running."}
	return {"queued": True, "submission": submission_name}
