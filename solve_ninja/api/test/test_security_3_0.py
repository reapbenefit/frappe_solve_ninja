# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Attacks on Marketplace 3.0 features. Everything is rolled back."""

import json
from unittest.mock import patch

import frappe

from solve_ninja.api import consent, events_metadata, opportunity
from solve_ninja.api.test.test_security_group2 import Group2TestCase
from solve_ninja.api.v1 import mentorship_request
from solve_ninja.services.community_help_manager import CommunityHelpManager
from solve_ninja.solve_ninja.doctype.glific_settings.glific_settings import GlificSettings

ADULT = {"consent_type": "adult_self", "document_type": "Adult", "age_band": "18_plus"}


class TestPinsAndHelp(Group2TestCase):
	def help_request(self):
		doc = frappe.get_doc(
			{
				"doctype": "Community Help Request",
				"user": self.other.name,
				"title": "Security test",
				"need_help_with": "Security test request",
				"support_needed": "Security test support",
				"status": "Open",
				"guidelines_accepted": 1,
			}
		)
		doc.flags.ignore_mandatory = True
		doc.insert(ignore_permissions=True)
		return doc.name

	def test_pins_return_the_username(self):
		event = self.event(self.other.name)
		meta = events_metadata.get_or_create_metadata(event, user=self.other.name)
		frappe.set_user("Guest")
		for pinned in (0, 1):
			frappe.db.set_value("Events Metadata", meta.name, "grid_pinned", pinned)
			with self.subTest(pinned=pinned):
				result = events_metadata.get_public_pins(username=self.other.username)
				self.assertEqual(result["user"], self.other.username)
				self.assertEqual(event in [pin["event_id"] for pin in result["pins"]], bool(pinned))
				self.assertNotIn(self.other.mobile_no, frappe.as_json(result))

	def test_pins_cannot_be_looked_up_by_user_id(self):
		for user in ("Guest", self.me.name):
			frappe.set_user(user)
			for key in ("username", "user"):
				with self.subTest(user=user, key=key), self.assertRaises(frappe.DoesNotExistError):
					events_metadata.get_public_pins(**{key: self.other.name})
		frappe.set_user(self.me.name)
		self.assertEqual(events_metadata.get_public_pins(user=self.me.name)["user"], self.me.username)

	def test_opportunities_do_not_return_the_reviewer(self):
		kind = frappe.get_doc(
			{"doctype": "Opportunity Type", "type": "Security test", "reviewer_email": "reviewer@example.com"}
		).insert(ignore_permissions=True)
		frappe.set_user("Guest")
		self.assertEqual(opportunity.get_opportunity_doc("Security test"), {"name": kind.name, "type": kind.type})

	def test_ending_a_mentorship_sends_no_feedback_link(self):
		self.assertFalse(hasattr(mentorship_request, "get_mentorship_request_for_feedback"))
		request = frappe.new_doc("Mentorship Request")
		for state in ("Mentorship Completed", "Mentee Dropped-Out"):
			request.workflow_state = state
			before = frappe._dict(workflow_state="Mentorship Active")
			with (
				self.subTest(state=state),
				patch.object(request, "get_doc_before_save", return_value=before),
				patch.object(request, "add_comment") as comment,
				patch.object(request, "auto_assign_mentor"),
				patch.object(GlificSettings, "send_hsm_message") as send,
			):
				request.on_update()
				send.assert_not_called()
				comment.assert_called_once()

	def test_help_requests_do_not_return_the_phone(self):
		name = self.help_request()
		frappe.set_user(self.me.name)
		CommunityHelpManager.express_interest({"help_request": name, "how_can_help": "I can help with this test"})
		for user in ("Guest", self.me.name, self.other.name):
			frappe.set_user(user)
			with self.subTest(user=user):
				one, many = CommunityHelpManager.get(name).data, CommunityHelpManager.list_requests({}).data
				self.assertIn(self.other.username, frappe.as_json(one))
				self.assertIn(name, frappe.as_json(many))
				self.assertNotIn("@solveninja.org", frappe.as_json([one, many]))
		interests = frappe.as_json(CommunityHelpManager.list_interests(name).data)
		self.assertIn(self.me.username, interests)
		self.assertNotIn("@solveninja.org", interests)

	def test_help_records_are_closed_to_members_and_visitors(self):
		for doctype in ("Community Help Request", "Community Help Interest"):
			scrubbed = frappe.scrub(doctype)
			with open(frappe.get_module_path("Solve Ninja", "doctype", scrubbed, scrubbed + ".json")) as f:
				roles = {row["role"] for row in json.load(f)["permissions"]}
			self.assertEqual(roles, {"System Manager"})


class TestConsent(Group2TestCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("User Consent", {"user": ["in", [self.me.name, self.other.name]]})
		if not frappe.db.exists("Consent Document", {"document_type": "Adult", "is_active": 1}):
			frappe.get_doc(
				{
					"doctype": "Consent Document",
					"document_type": "Adult",
					"version": "security-test",
					"title": "Security test",
					"effective_from": frappe.utils.now_datetime(),
					"is_active": 1,
					"language": "en",
					"content": "<p>Test</p>",
				}
			).insert(ignore_permissions=True)

	def capture(self, user, channel, headers=None, **extra):
		with self.request(headers=headers), patch.object(consent, "_log_capture_failure"):
			return consent.capture_user_consent(user=user, channel=channel, **{**ADULT, **extra})

	def saved(self, user):
		return frappe.db.count("User Consent", {"user": user})

	def test_nobody_can_fake_consent(self):
		guardian = {"consent_type": "guardian", "document_type": "Guardian", "age_band": "under_18", "guardian_name": "X"}
		for secret in (None, "right"):
			for user in ("Guest", self.me.name):
				for channel in ("web_app", "whatsapp_bot"):
					for extra in ({}, guardian):
						frappe.set_user(user)
						with (
							self.subTest(secret=secret, user=user, channel=channel, extra=bool(extra)),
							patch.dict(frappe.local.conf, {"whatsapp_secret": secret}),
							self.assertRaises(frappe.PermissionError),
						):
							self.capture(self.other.name, channel, {"X-Whatsapp-Secret": "wrong"}, **extra)
		self.assertEqual(self.saved(self.other.name), 0)

	def test_status_is_private(self):
		with patch.dict(frappe.local.conf, {"whatsapp_secret": None}):
			for user in ("Guest", self.me.name):
				frappe.set_user(user)
				for who in ({"user": self.other.name}, {"mobile": self.other.mobile_no}):
					with self.subTest(user=user, who=list(who)), self.request():
						with self.assertRaises(frappe.PermissionError):
							consent.get_user_consent_status(**who)
			with self.request():
				self.assertEqual(consent.get_user_consent_status()["user"], self.me.name)

	def test_people_can_give_their_own_consent(self):
		frappe.set_user(self.me.name)
		result = self.capture(self.me.name, "web_app", consented_at="2020-01-01 00:00:00")
		self.assertTrue(result["is_consent_complete"])
		saved = frappe.db.get_value("User Consent", {"user": self.me.name}, "consented_at")
		self.assertGreater(saved.year, 2020)

	def test_whatsapp_and_services_can_record_consent(self):
		frappe.set_user("Guest")
		with patch.dict(frappe.local.conf, {"whatsapp_secret": "right"}):
			self.assertTrue(
				self.capture(self.other.name, "whatsapp_bot", {"X-Whatsapp-Secret": "right"})["is_consent_complete"]
			)
		frappe.set_user(self.service)
		self.assertTrue(self.capture(self.me.name, "whatsapp_bot")["is_consent_complete"])
