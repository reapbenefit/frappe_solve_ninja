# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from solve_ninja.api.badge_lines import get_action_badge_line
from solve_ninja.api.events import create_events
from solve_ninja.services.badge_lines import (
	BadgeLineDraft,
	BadgeLinesOutput,
	_instant_enabled,
	_rejected_words,
	_release_badge_lines_lock,
	generate_badge_lines,
	generate_badge_lines_for_event,
	queue_badge_lines,
)


def _make_user():
	email = f"badge-line-{frappe.generate_hash(length=8)}@solveninja.org"
	doc = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "Badge",
			"username": f"u{frappe.generate_hash(length=8)}",
			"send_welcome_email": 0,
			"user_type": "Website User",
		}
	)
	doc.insert(ignore_permissions=True)
	return doc


def _make_event(user_name):
	doc = frappe.get_doc(
		{
			"doctype": "Events",
			"title": "Production Incident Fix",
			"description": "Restored a system during deployment.",
			"user": user_name,
			"hours_invested": 0,
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	return doc


def _add_submission(user_name, event_name, raw_text):
	doc = frappe.get_doc(
		{
			"doctype": "Action Submission",
			"user": user_name,
			"event_id": event_name,
			"raw_text": raw_text,
			"hours_value": 1,
			"status": "Done",
		}
	)
	doc.insert(ignore_permissions=True)
	return doc


def _add_skill(user_name, event_name, badge, reason):
	log = frappe.get_doc(
		{
			"doctype": "Energy Point Log",
			"user": user_name,
			"type": "Auto",
			"reverted": 0,
			"points": 10,
			"reference_doctype": "Events",
			"reference_name": event_name,
			"badge": badge,
			"reason": reason,
		}
	)
	log.flags.ignore_permissions = True
	log.flags.ignore_mandatory = True
	log.flags.ignore_links = True
	log.insert()
	return log


class TestBadgeLines(IntegrationTestCase):
	def setUp(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")
		names = frappe.get_all("Badge", pluck="name", limit=2)
		self.assertGreaterEqual(len(names), 2)
		self.badge_a, self.badge_b = names[:2]
		self.user = _make_user()
		self.event = _make_event(self.user.name)
		_add_submission(self.user.name, self.event.name, "I fixed the outage and told the team what broke.")
		_add_skill(self.user.name, self.event.name, self.badge_a, "The student fixed the outage.")
		_add_skill(self.user.name, self.event.name, self.badge_b, "The student told the team what broke.")

	def test_one_call_writes_a_pair_per_badge_and_the_read_returns_it(self):
		calls = []

		async def fake_request(raw_text, badges, model=None, problems=None):
			calls.append((raw_text, [item["badge"] for item in badges]))
			return BadgeLinesOutput(
				no_action=False,
				lines=[
					BadgeLineDraft(
						badge=self.badge_a,
						support="solid",
						what_you_did="You fixed the outage and told the team what broke.",
						how_you_can_say_it='"I can work out the cause, like when I fixed the outage."',
					),
					BadgeLineDraft(
						badge=self.badge_b,
						support="solid",
						what_you_did="You told the team what broke.",
						how_you_can_say_it="I can explain a problem, like when I told the team.",
					),
				]
			)

		with patch("solve_ninja.services.badge_lines._request_lines", fake_request):
			self.assertEqual(generate_badge_lines(self.event.name), "generated")
			self.assertEqual(generate_badge_lines(self.event.name), "skipped")

		self.assertEqual(len(calls), 1)
		payload = get_action_badge_line(event_id=self.event.name, badge=self.badge_a)
		self.assertEqual(
			payload,
			{
				"event_id": self.event.name,
				"badge": self.badge_a,
				"what_you_did": "You fixed the outage and told the team what broke.",
				"how_you_can_say_it": "I can work out the cause, like when I fixed the outage.",
			},
		)

	def test_save_false_returns_lines_and_writes_nothing(self):
		async def fake_request(raw_text, badges, model=None, problems=None):
			return BadgeLinesOutput(
				no_action=False,
				lines=[
					BadgeLineDraft(
						badge=item["badge"],
						support="solid",
						what_you_did=f"You showed {item['badge']}.",
						how_you_can_say_it="I can say what I did, like when I fixed it.",
					)
					for item in badges
				]
			)

		with patch("solve_ninja.services.badge_lines._request_lines", fake_request):
			preview = generate_badge_lines(self.event.name, save=False)

		self.assertEqual(preview["title"], "Production Incident Fix")
		self.assertEqual(len(preview["badges"]), 2)
		self.assertFalse(
			frappe.db.exists("Action Badge Line", {"event": self.event.name, "badge": self.badge_a})
		)

	def test_a_valid_action_keeps_every_badge_line(self):
		calls = []

		async def fake_request(raw_text, badges, model=None, problems=None):
			calls.append(problems)
			return BadgeLinesOutput(
				no_action=False,
				lines=[
					BadgeLineDraft(
						badge=self.badge_a,
						support="solid",
						what_you_did="You identified the outage and fixed it.",
						how_you_can_say_it="I can spot problems, like when I fixed the outage.",
					),
					BadgeLineDraft(
						badge=self.badge_b,
						support="solid",
						what_you_did="You told the team what broke.",
						how_you_can_say_it="I can explain a problem, like when I told the team.",
					),
				],
			)

		with patch("solve_ninja.services.badge_lines._request_lines", fake_request):
			self.assertEqual(generate_badge_lines(self.event.name), "generated")

		self.assertEqual(calls, [None])
		kept = frappe.db.get_value(
			"Action Badge Line",
			{"event": self.event.name, "badge": self.badge_a},
			["what_you_did", "how_you_can_say_it", "support"],
			as_dict=True,
		)
		self.assertEqual(kept.what_you_did, "You identified the outage and fixed it.")
		self.assertEqual(kept.how_you_can_say_it, "I can spot problems, like when I fixed the outage.")
		self.assertEqual(kept.support, "thin")
		other = frappe.db.get_value(
			"Action Badge Line",
			{"event": self.event.name, "badge": self.badge_b},
			"support",
		)
		self.assertEqual(other, "solid")

	def test_no_action_stores_nothing(self):
		async def fake_request(raw_text, badges, model=None, problems=None):
			return BadgeLinesOutput(no_action=True, lines=[])

		with patch("solve_ninja.services.badge_lines._request_lines", fake_request):
			self.assertEqual(generate_badge_lines(self.event.name), "empty")

		self.assertFalse(frappe.db.exists("Action Badge Line", {"event": self.event.name}))

	def test_connecting_words_are_ignored_and_content_words_are_not(self):
		raw = "I fixed the outage during deployment."
		self.assertEqual(
			_rejected_words(
				"You fixed the outage during deployment.",
				"I can spot problems, like when I fixed the outage.",
				raw,
			),
			[],
		)
		rejected = _rejected_words(
			"You found the outage by organizing a diversion.",
			"I can spot problems, like when I fixed the outage.",
			raw,
		)
		self.assertIn("found", rejected)
		self.assertIn("organizing", rejected)

	def test_missing_row_returns_empty_sentences(self):
		payload = get_action_badge_line(event_id=self.event.name, badge=self.badge_a)
		self.assertEqual(payload["what_you_did"], "")
		self.assertEqual(payload["how_you_can_say_it"], "")

	def test_setting_off_queues_nothing(self):
		with patch("solve_ninja.services.badge_lines.frappe.get_site_config", return_value={}):
			self.assertFalse(_instant_enabled())
		with (
			patch("solve_ninja.services.badge_lines._instant_enabled", return_value=False),
			patch("solve_ninja.services.badge_lines.frappe.enqueue") as enqueue,
		):
			queue_badge_lines(self.event.name)
			frappe.db.after_commit.run()
		enqueue.assert_not_called()

	def test_queuing_twice_for_the_same_event_enqueues_once(self):
		calls = []

		def fake_enqueue(method, **kwargs):
			calls.append({"method": method, "job_id": kwargs.get("job_id"), "queue": kwargs.get("queue")})

		model_calls = []

		async def fake_request(raw_text, badges, model=None, problems=None):
			model_calls.append(badges)
			return _valid_output(badges)

		try:
			with (
				patch("solve_ninja.services.badge_lines._instant_enabled", return_value=True),
				patch("solve_ninja.services.badge_lines.frappe.enqueue", fake_enqueue),
			):
				queue_badge_lines(self.event.name)
				queue_badge_lines(self.event.name)
				frappe.db.after_commit.run()
			self.assertEqual(len(calls), 1)
			self.assertEqual(calls[0]["queue"], "long")
			self.assertEqual(calls[0]["job_id"], f"badge_lines::{self.event.name}")
			self.assertIn("generate_badge_lines_for_event", calls[0]["method"])

			with patch("solve_ninja.services.badge_lines._request_lines", fake_request):
				status = generate_badge_lines_for_event(self.event.name)
			self.assertEqual(len(model_calls), 1)
			self.assertEqual(status, "generated")
			self.assertTrue(frappe.db.exists("Action Badge Line", {"event": self.event.name}))
		finally:
			_release_badge_lines_lock(self.event.name)

	def test_job_skips_the_model_when_lines_are_current(self):
		async def fake_request(raw_text, badges, model=None, problems=None):
			return _valid_output(badges)

		with patch("solve_ninja.services.badge_lines._request_lines", fake_request):
			self.assertEqual(generate_badge_lines(self.event.name), "generated")

		def fail_if_called(*args, **kwargs):
			raise AssertionError("model was called")

		with patch("solve_ninja.services.badge_lines._request_lines", fail_if_called):
			self.assertEqual(generate_badge_lines_for_event(self.event.name), "skipped")

	def test_action_with_no_raw_text_is_skipped(self):
		event = _make_event(self.user.name)
		_add_skill(self.user.name, event.name, self.badge_a, "The student fixed the outage.")

		def fail_if_called(*args, **kwargs):
			raise AssertionError("model was called")

		with patch("solve_ninja.services.badge_lines._request_lines", fail_if_called):
			self.assertEqual(generate_badge_lines_for_event(event.name), "empty")

	def test_failing_model_call_does_not_break_create_events(self):
		def fake_enqueue(method, **kwargs):
			if "generate_badge_lines_for_event" not in str(method):
				return
			with patch(
				"solve_ninja.services.badge_lines.generate_badge_lines",
				side_effect=RuntimeError("model down"),
			):
				self.assertEqual(generate_badge_lines_for_event(kwargs["event_id"]), "failed")

		response = _post_event(self, enqueue=fake_enqueue)
		body = json.loads(response.data)
		self.assertEqual(response.status_code, 200)
		self.assertEqual(body["status"], "success")
		self.assertTrue(frappe.db.exists("Events", body["message"]["name"]))

	def test_queue_failure_does_not_break_create_events(self):
		def fake_enqueue(method, **kwargs):
			if "generate_badge_lines_for_event" not in str(method):
				return
			raise RuntimeError("redis down")

		response = _post_event(self, enqueue=fake_enqueue)
		body = json.loads(response.data)
		self.assertEqual(response.status_code, 200)
		self.assertEqual(body["status"], "success")
		self.assertTrue(frappe.db.exists("Events", body["message"]["name"]))


def _valid_output(badges):
	return BadgeLinesOutput(
		no_action=False,
		lines=[
			BadgeLineDraft(
				badge=item["badge"],
				support="solid",
				what_you_did="You fixed the outage and told the team what broke.",
				how_you_can_say_it="I can work out the cause, like when I fixed the outage.",
			)
			for item in badges
		],
	)


def _post_event(test, enqueue):
	sample = frappe.db.get_value(
		"Events",
		{"type": ("is", "set"), "category": ("is", "set"), "sub_type": ("is", "set")},
		["type", "category", "subcategory", "sub_type", "impacted_entity_unit"],
		as_dict=True,
	)
	test.assertTrue(sample)
	payload = {
		"event_id": frappe.generate_hash(length=10),
		"title": "Cleared leaves from the footpath",
		"description": "Cleared dry leaves from the footpath.",
		"user": test.user.name,
		"type": sample.type,
		"category": sample.category,
		"subcategory": sample.subcategory,
		"sub_type": sample.sub_type,
		"impacted_entity_count": "1",
		"impacted_entity_unit": sample.impacted_entity_unit,
		"hours_invested": 1,
		"skills": [{"label": "Applied Empathy", "summary": "Cleared the leaves.", "level": ""}],
	}
	frappe.local.request = frappe._dict(method="POST", data=json.dumps(payload))

	def run_callbacks(*args, **kwargs):
		frappe.db.after_commit.run()

	with (
		patch("solve_ninja.services.badge_lines._instant_enabled", return_value=True),
		patch("solve_ninja.services.badge_lines.frappe.enqueue", enqueue),
		patch("frappe.db.commit", run_callbacks),
	):
		return create_events()
