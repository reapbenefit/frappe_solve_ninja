# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Visitors see followers and views, never contact details. Everything is rolled back."""

from unittest.mock import patch

import frappe

from solve_ninja.access import hide_contacts
from solve_ninja.api import community, milestones, profile
from solve_ninja.api.test.test_security_group2 import Group2TestCase


class TestPublicProfile(Group2TestCase):
	def get(self, username, user="Guest"):
		frappe.set_user(user)
		with patch.object(profile, "limit_visitors"):
			return profile.get_user_profile(username)

	def test_visitor_gets_the_same_numbers_as_a_member(self):
		busy = frappe.db.sql(
			"""select u.username from `tabNinja Profile` n join `tabUser` u on u.name = n.name
			where u.enabled = 1 and n.followers_count > 0 and n.project_views > 0 order by n.project_views desc limit 1"""
		)[0][0]
		visitor, member = self.get(busy), self.get(busy, self.me.name)
		self.assertGreater(visitor.project_views, 0)
		self.assertEqual(visitor.project_views, member.project_views)
		for field in ("followers_count", "following_count", "ninja_level"):
			self.assertEqual(visitor.ninja_profile[field], member.ninja_profile[field])
		for key in ("actions", "experience", "education", "interests"):
			self.assertEqual(len(visitor[key]), len(member[key]))
		self.assertEqual([a.views for a in visitor.actions], [a.views for a in member.actions])

	def test_visitor_never_gets_contact_details(self):
		self.event(self.other.name)
		frappe.db.set_value("User", self.other.name, {"bio": "Call 98765 43210 or a@b.org", "full_name": self.other.mobile_no})
		data = self.get(self.other.username)
		text = frappe.as_json(data)
		for private in (self.other.name, self.other.mobile_no[-10:], "98765 43210", "a@b.org"):
			self.assertNotIn(private, text)
		for key in ("email", "mobile_no", "birth_date", "gender", "name", "enabled", "last_active"):
			self.assertNotIn(key, data.current_user)
		self.assertEqual(set(data.user_metadata or {}), {"active_since"} if data.user_metadata else set())

	def test_visitor_may_only_use_a_username(self):
		for name in (self.other.name, None, "", "me"):
			with self.subTest(name=name), self.assertRaises(frappe.PermissionError):
				self.get(name)
		for name in ("no-such-user-here", ["like", "%"], {"a": 1}):
			with self.subTest(name=name), self.assertRaises(frappe.DoesNotExistError):
				self.get(name)
		for name in ("administrator", "guest"):
			with self.subTest(name=name), self.assertRaises((frappe.PermissionError, frappe.DoesNotExistError)):
				self.get(name)

	def test_disabled_accounts_are_hidden(self):
		frappe.db.set_value("User", self.other.name, "enabled", 0)
		with self.assertRaises(frappe.DoesNotExistError):
			self.get(self.other.username)

	def test_very_large_accounts_skip_the_action_list(self):
		with patch.object(profile, "PUBLIC_ACTIONS_MAX", -1), patch.object(profile, "_get_user_actions") as load:
			self.assertEqual(self.get(self.other.username).actions, [])
		load.assert_not_called()

	def test_visits_are_limited(self):
		frappe.set_user("Guest")
		with patch.object(profile, "limit_visitors", side_effect=frappe.TooManyRequestsError):
			with self.assertRaises(frappe.TooManyRequestsError):
				profile.get_user_profile(self.other.username)

	def test_hidden_contacts(self):
		for text in (
			"call 9876543210", "+91 98765-43210", "x 919876543210.", "ph.9876543210", "mob-09876543210",
			"9876543210/9123456789", "987-654-3210", "9876 543 210", "wa.me/919876543210",
		):  # fmt: skip
			self.assertNotRegex(hide_contacts(text), r"\d{3}")
		for text in ("Planted 1200 trees in 2024", "9-10-2023 1200", "2024-12-28 10:30", "12.9716, 77.5946123", None, 5):
			self.assertEqual(hide_contacts(text), text)

	def test_milestones_hide_contacts_from_visitors(self):
		event = self.event(self.other.name)
		frappe.db.set_value("Events", event, {"title": "Call 9876543210", "description": "x" * 272 + " 9876543210 a@b.org"})
		catalog = milestones.get_milestone_theme_catalog()
		category = frappe.db.get_value("Events", event, "category")
		theme = milestones.resolve_theme_id_for_category(category, catalog)
		texts = {}
		for user in ("Guest", self.me.name):
			frappe.set_user(user)
			rows = milestones.get_milestone_theme_actions(self.other.username, theme, limit=50)["actions"]
			row = next(row for row in rows if row["event_id"] == event)
			texts[user] = f"{row['title']} {row['description']}"
		self.assertNotRegex(texts["Guest"], r"\d{4}|@")
		self.assertIn("9876543210", texts[self.me.name])

	def test_milestones_for_visitors_need_a_username_and_a_normal_account(self):
		self.event(self.other.name)
		frappe.set_user("Guest")
		for name in (self.other.name, None, "me"):
			with self.subTest(name=name), self.assertRaises(frappe.PermissionError):
				milestones.get_milestone_themes_summary(name)
		count = lambda: sum(t["action_count"] for t in milestones.get_milestone_themes_summary(self.other.username)["themes"])
		self.assertGreater(count(), 0)
		with patch.object(milestones, "PUBLIC_ACTIONS_MAX", 0):
			self.assertEqual(count(), 0)
			frappe.set_user(self.me.name)
			self.assertGreater(count(), 0)

	def test_community_feed_hides_contacts_from_visitors(self):
		event = self.event(self.other.name)
		values = {"title": "Call 9876543210", "description": "x" * 272 + " 9876543210 a@b.org", "date_of_action": "2099-01-01"}
		frappe.db.set_value("Events", event, values)
		texts = {}
		for user in ("Guest", self.me.name):
			frappe.set_user(user)
			row = next(row for row in community.get_public_actions(limit=50)["actions"] if row["event_id"] == event)
			texts[user] = f"{row['title']} {row['description']}"
		self.assertNotRegex(texts["Guest"], r"\d{4}|@")
		self.assertIn("9876543210", texts[self.me.name])
