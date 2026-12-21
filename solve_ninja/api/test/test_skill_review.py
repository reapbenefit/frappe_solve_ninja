# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from solve_ninja.api.skill_review import get_action_skill_reviews, save_action_skill_review


def _make_user():
	email = f"skill-review-{frappe.generate_hash(length=8)}@solveninja.org"
	doc = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "Review",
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
			"title": "Skill review action",
			"description": "Action for skill review tests.",
			"user": user_name,
			"hours_invested": 0,
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	return doc


def _add_skill(user_name, event_name, badge):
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
			"reason": "Awarded for the test action.",
		}
	)
	log.flags.ignore_permissions = True
	log.flags.ignore_mandatory = True
	log.flags.ignore_links = True
	log.insert()
	return log


class TestSkillReview(IntegrationTestCase):
	def setUp(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")
		names = frappe.get_all("Badge", pluck="name", limit=3)
		self.assertGreaterEqual(len(names), 3)
		self.badge_a, self.badge_b, self.badge_c = names[:3]
		self.owner = _make_user()
		self.other = _make_user()
		self.event = _make_event(self.owner.name)
		self.log = _add_skill(self.owner.name, self.event.name, self.badge_a)
		_add_skill(self.owner.name, self.event.name, self.badge_b)
		frappe.set_user(self.owner.name)

	def tearDown(self):
		frappe.set_user("Administrator")

	def _counts(self):
		return {
			"logs": frappe.db.count("Energy Point Log", {"reference_name": self.event.name}),
			"lines": frappe.db.count("Action Badge Line", {"event": self.event.name}),
			"log_badge": frappe.db.get_value("Energy Point Log", self.log.name, "badge"),
			"log_reverted": frappe.db.get_value("Energy Point Log", self.log.name, "reverted"),
		}

	def test_owner_can_save_agreed(self):
		before = self._counts()
		saved = save_action_skill_review(
			event_id=self.event.name, badge=self.badge_a, status="Agreed"
		)
		self.assertEqual(saved["status"], "Agreed")
		self.assertEqual(saved["suggested_skill"], "")
		self.assertTrue(saved["reviewed_on"])
		self.assertEqual(self._counts(), before)

	def test_owner_can_save_disagreed_with_no_suggestion(self):
		saved = save_action_skill_review(
			event_id=self.event.name, badge=self.badge_a, status="Disagreed"
		)
		self.assertEqual(saved["status"], "Disagreed")
		self.assertEqual(saved["suggestion_kind"], "")
		self.assertEqual(saved["suggested_skill"], "")
		self.assertEqual(saved["suggested_note"], "")

	def test_owner_can_add_suggested_skill_after_disagreed(self):
		save_action_skill_review(event_id=self.event.name, badge=self.badge_a, status="Disagreed")
		saved = save_action_skill_review(
			event_id=self.event.name,
			badge=self.badge_a,
			status="Disagreed",
			suggested_skill=self.badge_c,
		)
		self.assertEqual(saved["status"], "Disagreed")
		self.assertEqual(saved["suggested_skill"], self.badge_c)
		self.assertEqual(saved["suggestion_kind"], "skill")

	def test_owner_can_add_suggested_note_after_disagreed(self):
		save_action_skill_review(event_id=self.event.name, badge=self.badge_a, status="Disagreed")
		saved = save_action_skill_review(
			event_id=self.event.name,
			badge=self.badge_a,
			status="Disagreed",
			suggested_note="None of these fit this action.",
		)
		self.assertEqual(saved["suggested_note"], "None of these fit this action.")
		self.assertEqual(saved["suggestion_kind"], "other")
		self.assertEqual(saved["suggested_skill"], "")

	def test_owner_can_save_disagreed_and_suggestion_together(self):
		saved = save_action_skill_review(
			event_id=self.event.name,
			badge=self.badge_a,
			status="Disagreed",
			suggested_skill=self.badge_c,
			suggestion_kind="skill",
		)
		self.assertEqual(saved["status"], "Disagreed")
		self.assertEqual(saved["suggested_skill"], self.badge_c)

	def test_second_answer_does_not_change_the_first(self):
		save_action_skill_review(event_id=self.event.name, badge=self.badge_a, status="Agreed")
		saved = save_action_skill_review(
			event_id=self.event.name, badge=self.badge_a, status="Disagreed"
		)
		self.assertEqual(saved["status"], "Agreed")

	def test_suggestion_cannot_change_after_it_is_saved(self):
		save_action_skill_review(
			event_id=self.event.name,
			badge=self.badge_a,
			status="Disagreed",
			suggested_skill=self.badge_c,
		)
		saved = save_action_skill_review(
			event_id=self.event.name,
			badge=self.badge_a,
			status="Disagreed",
			suggested_note="Changed my mind.",
		)
		self.assertEqual(saved["suggested_skill"], self.badge_c)
		self.assertEqual(saved["suggested_note"], "")

	def test_another_user_cannot_read_or_save(self):
		frappe.set_user(self.other.name)
		with self.assertRaises(frappe.PermissionError):
			get_action_skill_reviews(event_id=self.event.name)
		with self.assertRaises(frappe.PermissionError):
			save_action_skill_review(event_id=self.event.name, badge=self.badge_a, status="Agreed")

	def test_guest_cannot_read_or_save(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			get_action_skill_reviews(event_id=self.event.name)
		with self.assertRaises(frappe.PermissionError):
			save_action_skill_review(event_id=self.event.name, badge=self.badge_a, status="Agreed")

	def test_get_returns_pending_for_unanswered_badges(self):
		save_action_skill_review(event_id=self.event.name, badge=self.badge_a, status="Agreed")
		payload = get_action_skill_reviews(event_id=self.event.name)
		by_badge = {item["badge"]: item for item in payload["reviews"]}
		self.assertEqual(by_badge[self.badge_a]["status"], "Agreed")
		self.assertEqual(by_badge[self.badge_b]["status"], "Pending")
		self.assertFalse(payload["finished"])

	def test_suggested_skill_cannot_equal_the_reviewed_badge(self):
		with self.assertRaises(frappe.ValidationError):
			save_action_skill_review(
				event_id=self.event.name,
				badge=self.badge_a,
				status="Disagreed",
				suggested_skill=self.badge_a,
			)

	def test_save_does_not_change_points_or_badge_lines(self):
		frappe.get_doc(
			{
				"doctype": "Action Badge Line",
				"event": self.event.name,
				"badge": self.badge_a,
				"what_you_did": "You fixed the outage.",
				"how_you_can_say_it": "I can fix an outage, like when I fixed the outage.",
			}
		).insert(ignore_permissions=True)
		before = self._counts()
		line_text = frappe.db.get_value(
			"Action Badge Line",
			{"event": self.event.name, "badge": self.badge_a},
			"what_you_did",
		)
		save_action_skill_review(
			event_id=self.event.name,
			badge=self.badge_a,
			status="Disagreed",
			suggested_note="This was something else.",
		)
		self.assertEqual(self._counts(), before)
		self.assertEqual(
			frappe.db.get_value(
				"Action Badge Line",
				{"event": self.event.name, "badge": self.badge_a},
				"what_you_did",
			),
			line_text,
		)
