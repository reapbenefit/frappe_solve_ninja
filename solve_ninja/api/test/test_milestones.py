# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from solve_ninja.api.marketplace_utils import (
	get_milestone_theme_catalog,
	resolve_theme_id_for_category,
)
from solve_ninja.api.milestones import (
	get_milestone_theme_actions,
	get_milestone_themes_summary,
)
from solve_ninja.patches.seed_milestone_themes import execute as seed_milestone_themes
from solve_ninja.solve_ninja.doctype.milestone_theme.milestone_theme import (
	clear_milestone_theme_cache,
)


def _make_user(email_prefix, first_name=None):
	email = f"{email_prefix}-{frappe.generate_hash(length=8)}@solveninja.org"
	username = f"u{frappe.generate_hash(length=8)}"
	doc = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": first_name or email_prefix,
			"username": username,
			"send_welcome_email": 0,
			"user_type": "Website User",
		}
	)
	doc.insert(ignore_permissions=True)
	frappe.db.commit()
	return doc


def _ensure_category(name):
	if frappe.db.exists("Event Category", name):
		return name
	doc = frappe.get_doc(
		{
			"doctype": "Event Category",
			"category": name,
			"icon": "/files/test-category.png",
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	frappe.db.commit()
	return doc.name


def _make_event(user_name, title, category, date_of_action=None):
	doc = frappe.get_doc(
		{
			"doctype": "Events",
			"title": title,
			"description": "Milestone test action",
			"user": user_name,
			"hours_invested": 1,
			"category": category or None,
		}
	)
	if date_of_action:
		doc.date_of_action = date_of_action
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.flags.ignore_links = True
	doc.insert()
	frappe.db.commit()
	return doc


def _pick_badges(n=2):
	names = frappe.get_all("Badge", pluck="name", limit=n)
	while len(names) < n:
		names.append(f"Test Badge {len(names)+1}-{frappe.generate_hash(length=4)}")
		if not frappe.db.exists("Badge", names[-1]):
			b = frappe.get_doc(
				{
					"doctype": "Badge",
					"title": names[-1],
					"badge_name": names[-1],
				}
			)
			b.flags.ignore_permissions = True
			b.flags.ignore_mandatory = True
			b.insert()
			frappe.db.commit()
	return names[:n]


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
			"reason": "test skill",
		}
	)
	log.flags.ignore_permissions = True
	log.flags.ignore_mandatory = True
	log.flags.ignore_links = True
	log.insert()
	frappe.db.commit()
	return log


class TestMilestones(IntegrationTestCase):
	def setUp(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")
		self.tracked_categories = []
		for name in ("Waste", "Floods", "Other", "UnmappedCatXYZ"):
			created = not frappe.db.exists("Event Category", name)
			_ensure_category(name)
			if created:
				self.tracked_categories.append(name)

		seed_milestone_themes()
		clear_milestone_theme_cache()

		self.badge_a, self.badge_b = _pick_badges(2)
		self.user = _make_user("miles", first_name="Miles")
		self.waste_event = _make_event(
			self.user.name,
			"Waste cleanup",
			"Waste",
			date_of_action="2099-01-02 10:00:00",
		)
		self.flood_event = _make_event(
			self.user.name,
			"Flood watch",
			"Floods",
			date_of_action="2099-01-03 10:00:00",
		)
		self.blank_event = _make_event(
			self.user.name,
			"No category action",
			None,
			date_of_action="2099-01-01 10:00:00",
		)
		frappe.db.set_value("Events", self.blank_event.name, "category", None)
		self.unmapped_event = _make_event(
			self.user.name,
			"Weird category",
			"UnmappedCatXYZ",
			date_of_action="2098-12-31 10:00:00",
		)
		_add_skill(self.user.name, self.waste_event.name, self.badge_a)
		_add_skill(self.user.name, self.waste_event.name, self.badge_a)
		_add_skill(self.user.name, self.flood_event.name, self.badge_b)
		frappe.db.commit()

	def tearDown(self):
		frappe.set_user("Administrator")
		clear_milestone_theme_cache()
		for event in (
			getattr(self, "waste_event", None),
			getattr(self, "flood_event", None),
			getattr(self, "blank_event", None),
			getattr(self, "unmapped_event", None),
		):
			if not event:
				continue
			frappe.db.delete(
				"Energy Point Log",
				{"reference_doctype": "Events", "reference_name": event.name},
			)
			if frappe.db.exists("Events Metadata", {"event": event.name}):
				meta = frappe.db.exists("Events Metadata", {"event": event.name})
				frappe.delete_doc("Events Metadata", meta, ignore_permissions=True, force=True)
			if frappe.db.exists("Events", event.name):
				frappe.delete_doc("Events", event.name, ignore_permissions=True, force=True)
		if getattr(self, "user", None) and frappe.db.exists("User", self.user.name):
			frappe.db.delete("Has Role", {"parent": self.user.name})
			frappe.delete_doc("User", self.user.name, ignore_permissions=True, force=True)
		frappe.db.commit()

	def test_resolve_mapped_and_unsure(self):
		catalog = get_milestone_theme_catalog(use_cache=False)
		self.assertEqual(
			resolve_theme_id_for_category("Waste", catalog),
			"Waste & Cleanliness",
		)
		self.assertEqual(
			resolve_theme_id_for_category("Floods", catalog),
			"Water & Flooding",
		)
		self.assertEqual(resolve_theme_id_for_category(None, catalog), "Unsure")
		self.assertEqual(
			resolve_theme_id_for_category("UnmappedCatXYZ", catalog),
			"Unsure",
		)

	def test_summary_counts_and_skills(self):
		frappe.set_user("Guest")
		result = get_milestone_themes_summary(username=self.user.username)
		by_id = {row["id"]: row for row in result["themes"]}

		self.assertEqual(by_id["Waste & Cleanliness"]["action_count"], 1)
		self.assertEqual(by_id["Waste & Cleanliness"]["skill_count"], 1)
		self.assertEqual(by_id["Water & Flooding"]["action_count"], 1)
		self.assertEqual(by_id["Water & Flooding"]["skill_count"], 1)
		self.assertEqual(by_id["Unsure"]["action_count"], 2)
		self.assertGreaterEqual(len(result["themes"]), 9)

	def test_theme_actions_pagination_and_skills(self):
		frappe.set_user("Guest")
		page = get_milestone_theme_actions(
			username=self.user.username,
			theme="Waste & Cleanliness",
			limit=10,
			offset=0,
		)
		self.assertEqual(page["total"], 1)
		self.assertEqual(len(page["actions"]), 1)
		action = page["actions"][0]
		self.assertEqual(action["event_id"], self.waste_event.name)
		self.assertEqual(action["category"], "Waste")
		self.assertEqual(
			action["skills"],
			[{"name": self.badge_a, "label": self.badge_a}],
		)

		water = get_milestone_theme_actions(
			username=self.user.username,
			theme="Water & Flooding",
			limit=1,
			offset=0,
		)
		self.assertEqual(water["actions"][0]["event_id"], self.flood_event.name)
		self.assertEqual(
			water["actions"][0]["skills"],
			[{"name": self.badge_b, "label": self.badge_b}],
		)
