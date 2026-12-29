# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Profiles built from Frappe's own data ("Use Frappe for profiles"). Everything is rolled back."""

import json
from unittest.mock import patch

import frappe

from solve_ninja.api import user as user_api
from solve_ninja.api.test.test_security_group2 import Group2TestCase
from solve_ninja.api.v1 import portfolio
from solve_ninja.services import profile_builder

PHONE = "9876543210"
# What CMP returns and the website reads.
PROFILE_KEYS = {
	"first_name", "last_name", "username", "is_verified", "bio", "image", "location_state", "location_city",
	"location_country", "highlight", "communities", "actions", "skills", "expert_reviews", "partner",
}  # fmt: skip
ACTION_KEYS = {
	"uuid", "title", "hours_invested", "description", "status", "is_verified", "is_pinned", "category", "type",
	"created_at", "date_of_action", "attachment1", "attachment2", "skills",
}  # fmt: skip


class TestFrappeProfiles(Group2TestCase):
	def setUp(self):
		super().setUp()
		self.start(portfolio, "_setting", return_value=True)
		self.cmp = self.start(portfolio, "_cmp", side_effect=AssertionError("CMP must not be called"))
		self.start(portfolio, "limit_visitors")
		self.start(frappe, "enqueue")
		self.key = f"frappe_portfolio:{self.me.username}"
		frappe.cache.delete_value(self.key)
		self.addCleanup(frappe.cache.delete_value, self.key)
		skills = [b.name for b in frappe.get_all("Badge", ["name", "_user_tags"]) if "skill" in (b._user_tags or "")]
		self.skill, self.other_skill = skills[:2]
		frappe.db.delete("Energy Point Log", {"user": self.me.name})
		frappe.db.delete("Events", {"user": self.me.name})
		self.action = self.add_action("Old", "2026-01-01 10:00:00")

	def start(self, target, name, **kwargs):
		patcher = patch.object(target, name, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def add_action(self, title, date, description="Cleaned a drain"):
		"""Written straight to the table, so no hook can send a message."""
		doc = frappe.new_doc("Events")
		sample = frappe.get_all("Events", {"category": ["is", "set"]}, ["type", "category"], limit=1)[0]
		doc.update({"title": title, "description": description, "user": self.me.name, "date_of_action": date, **sample})
		doc.name = frappe.generate_hash(length=20)
		doc.db_insert()
		return doc.name

	def add_skill(self, action, badge, reason="why"):
		doc = frappe.new_doc("Energy Point Log")
		doc.update(
			{
				"user": self.me.name, "type": "Auto", "points": 100, "badge": badge, "rule": badge, "reason": reason,
				"reference_doctype": "Events", "reference_name": action, "reverted": 0,
			}
		)  # fmt: skip
		doc.name = frappe.generate_hash(length=20)
		doc.db_insert()

	def get(self, user="Guest"):
		frappe.set_user(user)
		return portfolio.get_portfolio(self.me.username)

	def test_same_shape_as_cmp_without_calling_it(self):
		self.add_skill(self.action, self.skill)
		profile = self.get()
		self.assertEqual(set(profile), PROFILE_KEYS)
		self.assertEqual(set(profile["actions"][0]), ACTION_KEYS)
		self.assertEqual(
			set(profile["actions"][0]["skills"][0]), {"name", "label", "relevance", "response", "microskill"}
		)
		self.assertEqual(set(profile["skills"][0]), {"id", "name", "label", "history"})
		json.dumps(profile)
		self.cmp.assert_not_called()

	def test_newest_action_first(self):
		new = self.add_action("New", "2026-02-01 10:00:00")
		self.assertEqual([a["uuid"] for a in self.get()["actions"]], [new, self.action])

	def test_contact_details_are_hidden_from_others_only(self):
		self.add_action(f"Call {PHONE}", "2026-02-01 10:00:00", f"Ring {PHONE} or a@example.com")
		self.add_skill(self.action, self.skill, reason=f"Asked {PHONE}")
		frappe.db.set_value("User", self.me.name, {"bio": f"My number is {PHONE}", "first_name": PHONE})
		for user in ("Guest", self.other.name):
			frappe.cache.delete_value(self.key)
			text = json.dumps(self.get(user))
			for private in (PHONE, "a@example.com", self.me.name):
				self.assertNotIn(private, text)
			self.assertIn("[hidden]", text)
		self.assertIn(PHONE, json.dumps(self.get(self.me.name)))
		# The owner's version is never kept for others.
		self.assertNotIn(PHONE, json.dumps(self.get()))

	def test_repeated_skill_counts_once_and_keeps_the_reason(self):
		self.add_skill(self.action, self.skill, reason="")
		self.add_skill(self.action, self.skill, reason="Real reason")
		self.add_skill(self.action, self.skill, reason="")
		profile = self.get()
		self.assertEqual([s["relevance"] for s in profile["actions"][0]["skills"]], ["Real reason"])
		self.assertEqual([len(s["history"]) for s in profile["skills"]], [1])

	def test_only_real_skills_of_existing_actions_count(self):
		self.add_skill(self.action, "Not a skill badge")
		self.add_skill("deleted-action", self.other_skill)
		self.add_skill(self.action, self.skill)
		self.assertEqual([s["label"] for s in self.get()["skills"]], [self.skill])

	def test_import_accounts_do_not_load_their_actions(self):
		with patch.object(profile_builder, "ACTIONS_MAX", 0):
			profile = self.get()
		self.assertEqual((profile["actions"], profile["skills"]), ([], []))

	def test_cache_is_used_for_others_but_not_the_owner(self):
		with patch.object(portfolio, "build_profile", wraps=profile_builder.build_profile) as build:
			self.get()
			self.get()
			self.assertEqual(build.call_count, 1)
			self.get(self.me.name)
			self.assertEqual(build.call_count, 2)

	def test_disabled_and_unknown_people_are_not_found(self):
		frappe.db.set_value("User", self.me.name, "enabled", 0)
		with self.assertRaises(frappe.DoesNotExistError):
			self.get()
		for name in ("no-such-user-here", "", "administrator", self.me.name):
			with self.assertRaises(frappe.DoesNotExistError):
				portfolio.get_portfolio(name)


class TestSummaryRefresh(Group2TestCase):
	def refresh(self, use_frappe):
		frappe.set_user(self.me.name)
		with (
			patch.object(user_api, "_setting", return_value=use_frappe),
			patch.object(user_api, "queue_profile_summary") as queue,
			patch.object(user_api.requests, "post") as post,
		):
			post.return_value.status_code = 200
			response = user_api.update_user_summary(username=self.me.username)
		self.assertEqual(response.status_code, 200)
		return queue, post

	def test_setting_chooses_frappe_or_cmp(self):
		queue, post = self.refresh(True)
		queue.assert_called_once_with(self.me.name)
		post.assert_not_called()
		queue, post = self.refresh(False)
		queue.assert_not_called()
		post.assert_called_once()

	def test_only_for_yourself(self):
		frappe.set_user(self.other.name)
		with patch.object(user_api, "queue_profile_summary") as queue, self.assertRaises(frappe.PermissionError):
			user_api.update_user_summary(username=self.me.username)
		queue.assert_not_called()
