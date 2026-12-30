"""Single-message actions processed in Frappe instead of CMP ("Use Frappe for action extraction")."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from solve_ninja.api import single_message_action as sma
from solve_ninja.services.action_extraction import extraction
from solve_ninja.services.action_extraction.actions import create_action_event
from solve_ninja.services.action_extraction.cmp_lists import (
	ActionCategory,
	ActionSubCategory,
	ActionSubType,
	ActionType,
)
from solve_ninja.services.action_extraction.cmp_skills import skill_to_name
from solve_ninja.services.user import user_manager

MODULE = "solve_ninja.api.single_message_action"
EXTRACTION = "solve_ninja.services.action_extraction.extraction"
SETTINGS = "Solve Ninja Settings"


class TestExtractionHelpers(unittest.TestCase):
	"""No database needed."""

	def test_classification_prompt_has_cmp_format_instructions(self):
		prompt = extraction.metadata_system_prompt()
		self.assertNotIn("{format_instructions}", prompt)
		self.assertIn("The output should be formatted as a JSON instance", prompt)
		self.assertIn('"thinking_steps"', prompt)

	def test_skill_rows_follow_cmp_seed_order_and_ids(self):
		rows = extraction.skills_data_from_names(["problem_solving", "citizenship"])
		self.assertEqual([r["name"] for r in rows], ["citizenship", "problem_solving"])
		names = list(skill_to_name)
		for row in rows:
			self.assertEqual(row["id"], names.index(row["name"]) + 1)
			self.assertEqual(row["label"], skill_to_name[row["name"]])

	def test_skills_get_relevance_and_unknown_skill_is_ignored(self):
		parsed = SimpleNamespace(
			skill_relevances=[
				SimpleNamespace(skill="citizenship", microskill_level="L2", relevance="r1", response="s1"),
				SimpleNamespace(skill="not_offered", microskill_level="L1", relevance="x", response="x"),
			]
		)
		client = SimpleNamespace(responses=SimpleNamespace(parse=lambda **kwargs: SimpleNamespace(output_parsed=parsed)))
		with patch(f"{EXTRACTION}.OpenAI", return_value=client), patch(f"{EXTRACTION}._api_key", return_value="k"):
			skills = extraction.get_skills([{"role": "user", "content": "x"}], ActionSubType.CHANGEMAKER_ADDA)
		self.assertEqual([s["name"] for s in skills], ["citizenship"])
		self.assertEqual((skills[0]["relevance"], skills[0]["response"], skills[0]["microskill_level"]), ("r1", "s1", "L2"))

	def test_run_extraction_returns_plain_values(self):
		metadata = {
			"thinking_steps": "t",
			"action_title": "Drain cleaning",
			"action_description": "Cleaned a drain",
			"action_type": list(ActionType)[0],
			"action_category": list(ActionCategory)[0],
			"action_subcategory": list(ActionSubCategory)[0],
			"action_subtype": ActionSubType.CHANGEMAKER_ADDA,
		}
		with patch(f"{EXTRACTION}.get_action_metadata", return_value=dict(metadata)), patch(
			f"{EXTRACTION}.get_skills", return_value=[{"name": "citizenship"}]
		) as get_skills:
			result = extraction.run_extraction([{"role": "user", "content": "x"}])
		get_skills.assert_called_once()
		self.assertEqual(get_skills.call_args.args[1], ActionSubType.CHANGEMAKER_ADDA)
		for key in ("action_type", "action_category", "action_subcategory", "action_subtype"):
			self.assertIs(type(result[key]), str)
		json.dumps(result)  # storable on the Action Submission


class TestSummaryInProgress(unittest.TestCase):
	def test_rules(self):
		now = now_datetime()
		recent, old = add_to_date(now, minutes=-5), add_to_date(now, hours=-3)
		self.assertTrue(user_manager.summary_in_progress("Pending", recent, now))
		self.assertTrue(user_manager.summary_in_progress("Processing", recent, now))
		# A lost job no longer blocks the user forever.
		self.assertFalse(user_manager.summary_in_progress("Pending", old, now))
		self.assertFalse(user_manager.summary_in_progress("Pending", None, now))
		self.assertFalse(user_manager.summary_in_progress("Success", recent, now))


def first_name(doctype, filters=None):
	names = frappe.get_all(doctype, filters=filters or {}, pluck="name", limit=1)
	return names[0] if names else None


class FrappeExtractionTestCase(IntegrationTestCase):
	SAVEPOINT = "frappe_action_extraction_test"

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		users = frappe.get_all(
			"User",
			filters=[["enabled", "=", 1], ["username", "is", "set"], ["name", "not in", ["Administrator", "Guest"]]],
			order_by="creation asc",
			limit=1,
			pluck="name",
		)
		cls.event_type = first_name("Event Type", {"is_group": 1})
		cls.sub_type = first_name("Event Type", {"is_group": 0})
		cls.category = first_name("Event Category")
		cls.subcategory = first_name("Event Sub Category")
		if not users or not all((cls.event_type, cls.sub_type, cls.category, cls.subcategory)):
			raise unittest.SkipTest("Needs a user with a username and Event Type/Category records on this site")
		cls.user = users[0]
		# A skill label and level that exist here, so the Energy Point Log links are valid.
		microskill = frappe.get_all("Microskill", fields=["badge", "level"], limit=1)
		cls.skill_label = microskill[0].badge if microskill else None
		cls.skill_level = microskill[0].level if microskill else None

	def setUp(self):
		frappe.db.savepoint(self.SAVEPOINT)
		# Keep everything inside the test savepoint.
		self.patches = [
			patch.object(frappe.db, "commit"),
			patch(f"{MODULE}._cmp", side_effect=AssertionError("CMP must not be called")),
			patch(f"{MODULE}.resume_glific_for_submission"),
			patch("frappe.enqueue"),
		]
		mocks = [p.start() for p in self.patches]
		self.enqueue = mocks[3]

	def tearDown(self):
		for p in self.patches:
			p.stop()
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point=self.SAVEPOINT)

	def set_switches(self, use_frappe, coach=False):
		frappe.db.set_single_value(SETTINGS, "use_frappe_action_extraction", int(use_frappe))
		frappe.db.set_single_value(SETTINGS, "include_coach_reply_in_extraction", int(coach))

	def submission(self, **fields):
		return frappe.get_doc(
			{
				"doctype": "Action Submission",
				"user": self.user,
				"raw_text": "Cleaned the drain near my school with friends.",
				"hours_value": 90,
				"hours_unit": "minutes",
				"status": "Pending",
				"last_completed_step": 0,
				**fields,
			}
		).insert(ignore_permissions=True)

	def extraction_result(self):
		skills = []
		if self.skill_label:
			skills.append(
				{
					"name": "x",
					"label": self.skill_label,
					"relevance": "why",
					"response": "you",
					"microskill_level": self.skill_level,
				}
			)
		return {
			"thinking_steps": "t",
			"action_title": "Drain cleaning",
			"action_description": "Cleaned a drain",
			"action_type": self.event_type,
			"action_category": self.category,
			"action_subcategory": self.subcategory,
			"action_subtype": self.sub_type,
			"skills": skills,
		}


class TestEngineChoice(FrappeExtractionTestCase):
	def test_switch_off_uses_cmp(self):
		self.set_switches(False)
		doc = self.submission()
		self.assertEqual(sma._extraction_engine(doc), "CMP")

	def test_switch_on_uses_frappe(self):
		self.set_switches(True)
		doc = self.submission()
		self.assertEqual(sma._extraction_engine(doc), "Frappe")
		self.assertEqual(frappe.db.get_value("Action Submission", doc.name, "extraction_engine"), "Frappe")

	def test_submission_cmp_already_started_stays_on_cmp(self):
		self.set_switches(True)
		doc = self.submission(last_completed_step=2, event_id="cmp-started")
		self.assertEqual(sma._extraction_engine(doc), "CMP")

	def test_engine_is_kept_on_retry(self):
		self.set_switches(True)
		doc = self.submission()
		sma._extraction_engine(doc)
		self.set_switches(False)
		doc.reload()
		self.assertEqual(sma._extraction_engine(doc), "Frappe")


class TestFrappePath(FrappeExtractionTestCase):
	def setUp(self):
		super().setUp()
		summary = patch("solve_ninja.services.user.user_manager.queue_profile_summary")
		self.queue_summary = summary.start()
		self.patches.append(summary)

	def process(self, doc, result=None, coach=False):
		self.set_switches(True, coach=coach)
		with patch(f"{EXTRACTION}.run_extraction", return_value=result or self.extraction_result()) as run:
			sma.process_submission(doc.name)
		doc.reload()
		return run

	def test_action_is_created_without_cmp(self):
		doc = self.submission()
		self.process(doc)

		self.assertEqual(doc.status, "Done")
		self.assertEqual(doc.extraction_engine, "Frappe")
		self.assertEqual(doc.action_title, "Drain cleaning")
		event = frappe.get_doc("Events", doc.event_id)
		self.assertEqual(event.user, frappe.db.get_value("User", self.user, "email"))
		self.assertEqual(event.source, "ConversationalBot")
		self.assertEqual((event.type, event.sub_type, event.category), (self.event_type, self.sub_type, self.category))
		self.assertAlmostEqual(event.hours_invested, 1.5)
		self.assertEqual(json.loads(doc.extraction)["action_title"], "Drain cleaning")
		self.queue_summary.assert_called_once_with(self.user)
		if self.skill_label:
			logs = frappe.get_all(
				"Energy Point Log",
				filters={"reference_doctype": "Events", "reference_name": doc.event_id},
				fields=["badge", "reason", "user"],
			)
			self.assertEqual([(l.badge, l.reason) for l in logs], [(self.skill_label, "why")])

	def test_retry_does_not_repeat_ai_or_duplicate_action(self):
		doc = self.submission()
		self.process(doc)
		frappe.db.set_value("Action Submission", doc.name, "status", "Failed")
		run = self.process(doc)
		run.assert_not_called()
		self.assertEqual(frappe.db.count("Events", {"name": doc.event_id}), 1)
		self.assertEqual(doc.status, "Done")

	def test_failure_marks_submission_failed(self):
		doc = self.submission()
		self.set_switches(True)
		with patch(f"{EXTRACTION}.run_extraction", side_effect=RuntimeError("AI down")), patch.object(
			frappe.db, "rollback"
		):
			with self.assertRaises(RuntimeError):
				sma.process_submission(doc.name)
		doc.reload()
		self.assertEqual(doc.status, "Failed")
		self.assertIn("AI down", doc.error)

	def test_coach_reply_is_added_like_cmp(self):
		doc = self.submission()
		coach = SimpleNamespace(
			model_dump=lambda: {
				"chain_of_thought": "c",
				"response": "Nice!",
				"is_done": True,
				"create_action": False,
				"language": "hindi",
			}
		)
		with patch(f"{EXTRACTION}.get_coach_reply", return_value=coach) as get_coach:
			run = self.process(doc, coach=True)
		get_coach.assert_called_once()
		history = run.call_args.args[0]
		self.assertEqual([m["role"] for m in history], ["user", "assistant", "assistant"])
		self.assertEqual(json.loads(history[2]["content"])["language"], "hindi")
		self.assertEqual((doc.suggested_followup, doc.language, doc.cmp_declined), ("Nice!", "hindi", 1))

	def test_without_coach_the_ai_sees_only_the_message(self):
		doc = self.submission()
		with patch(f"{EXTRACTION}.get_coach_reply") as get_coach:
			run = self.process(doc)
		get_coach.assert_not_called()
		self.assertEqual(run.call_args.args[0], [{"role": "user", "content": doc.raw_text}])

	def test_guest_job_creates_the_action_for_an_existing_user(self):
		"""Glific jobs run as Guest. Frappe extraction must still save the Events row."""
		doc = self.submission()
		frappe.set_user("Guest")
		self.process(doc)

		self.assertEqual(doc.status, "Done")
		self.assertTrue(frappe.db.exists("Events", doc.event_id))
		event = frappe.get_doc("Events", doc.event_id)
		self.assertEqual(event.user, frappe.db.get_value("User", self.user, "email"))
		self.assertEqual(frappe.session.user, self.user)

	def test_logged_in_web_job_keeps_the_session_user(self):
		doc = self.submission()
		frappe.set_user(self.user)
		self.process(doc)

		self.assertEqual(doc.status, "Done")
		self.assertTrue(frappe.db.exists("Events", doc.event_id))
		self.assertEqual(frappe.session.user, self.user)

	def test_system_manager_retry_keeps_the_session_user(self):
		doc = self.submission(status="Failed", extraction_engine="Frappe")
		self.set_switches(True)
		frappe.set_user("Administrator")

		result = sma.retry_submission(doc.name)

		self.assertTrue(result["queued"])
		self.assertEqual(frappe.session.user, "Administrator")
		self.enqueue.assert_called()

		with patch(f"{EXTRACTION}.run_extraction", return_value=self.extraction_result()):
			sma.process_submission(doc.name)
		doc.reload()

		self.assertEqual(doc.status, "Done")
		self.assertTrue(frappe.db.exists("Events", doc.event_id))
		self.assertEqual(frappe.session.user, "Administrator")


class TestGlificGuestJob(FrappeExtractionTestCase):
	def setUp(self):
		super().setUp()
		summary = patch("solve_ninja.services.user.user_manager.queue_profile_summary")
		self.queue_summary = summary.start()
		self.patches.append(summary)

	def test_assess_and_process_creates_the_action_as_guest(self):
		doc = self.submission(
			glific_contact_id="90123",
			glific_flow_id="456",
			action_completeness="Incomplete",
			missing_details="[]",
		)
		self.set_switches(True)
		frappe.set_user("Guest")
		assessment = sma.Assessment(
			reasoning="test",
			is_action=True,
			has_what=True,
			has_impact=False,
			has_how=True,
			has_with_whom=True,
			missing_details=["impact"],
		)

		with (
			patch(f"{MODULE}.assess_message", return_value=assessment),
			patch(f"{EXTRACTION}.run_extraction", return_value=self.extraction_result()),
		):
			sma.assess_and_process_submission(doc.name)
		doc.reload()

		self.assertEqual(doc.status, "Done")
		self.assertTrue(frappe.db.exists("Events", doc.event_id))
		event = frappe.get_doc("Events", doc.event_id)
		self.assertEqual(event.user, frappe.db.get_value("User", self.user, "email"))
		self.assertEqual(frappe.session.user, self.user)


class TestBadgeLines(FrappeExtractionTestCase):
	"""Actions saved by Frappe get their badge lines at once, like the ones CMP sends to create_events."""

	QUEUE = "solve_ninja.services.badge_lines.queue_badge_lines"

	def save_action(self):
		event_id = str(uuid4())
		# Linked first, as in process_submission, so no badge message is sent on WhatsApp.
		self.submission(event_id=event_id)
		result = self.extraction_result()
		create_action_event(event_id, self.user, result, result["skills"], 1.5)
		return event_id

	def badges(self, event_id):
		return frappe.get_all(
			"Energy Point Log", {"reference_doctype": "Events", "reference_name": event_id}, pluck="badge"
		)

	def test_queued_once_after_the_badges_are_saved(self):
		saved = []
		with patch(self.QUEUE, side_effect=lambda event_id: saved.append((event_id, self.badges(event_id)))):
			event_id = self.save_action()
		self.assertEqual(saved, [(event_id, [self.skill_label] if self.skill_label else [])])

	def test_queue_failure_does_not_stop_the_action(self):
		with patch(self.QUEUE, side_effect=RuntimeError("queue down")), patch("frappe.log_error") as log_error:
			event_id = self.save_action()
		self.assertTrue(frappe.db.exists("Events", event_id))
		log_error.assert_called_once()


class TestQueueProfileSummary(FrappeExtractionTestCase):
	def test_creates_user_metadata_and_queues(self):
		# No delete hooks; the test savepoint restores the row.
		frappe.db.delete("User Metadata", {"name": self.user})
		self.assertTrue(user_manager.queue_profile_summary(self.user))
		self.assertTrue(frappe.db.exists("User Metadata", self.user))
		self.assertEqual(frappe.db.get_value("User Metadata", self.user, "ai_summary_status"), "Pending")
		self.enqueue.assert_called_once()

	def test_skips_when_one_is_already_queued(self):
		user_manager.ensure_user_metadata(self.user)
		frappe.db.set_value(
			"User Metadata",
			self.user,
			{"ai_summary_status": "Pending", "ai_summary_processing_started_at": now_datetime()},
		)
		self.assertFalse(user_manager.queue_profile_summary(self.user))
		self.enqueue.assert_not_called()
