# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from solve_ninja.api.community import get_public_actions
from solve_ninja.api.events_metadata import get_or_create_metadata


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
			"user_image": f"/files/{username}.png",
		}
	)
	doc.insert(ignore_permissions=True)
	frappe.db.commit()
	return doc


def _make_event(user_name, title="Community action", date_of_action=None, attachment1=None):
	doc = frappe.get_doc(
		{
			"doctype": "Events",
			"title": title,
			"description": "A" * 400,
			"user": user_name,
			"hours_invested": 1,
			"attachment1": attachment1 or "",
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


class TestCommunityPublicActions(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.user_a = _make_user("comm-a", first_name="Alice")
		self.user_b = _make_user("comm-b", first_name="Bob")
		# Far-future dates so fixtures sort above production Events on this site.
		self.event_old = _make_event(
			self.user_a.name,
			title="Older action",
			date_of_action="2098-01-01 10:00:00",
			attachment1="/files/old.png",
		)
		self.event_new = _make_event(
			self.user_b.name,
			title="Newer action",
			date_of_action="2099-06-01 10:00:00",
		)
		meta = get_or_create_metadata(self.event_new.name, user=self.user_b.name)
		meta.location = "Bengaluru"
		meta.flags.ignore_permissions = True
		meta.save()
		frappe.db.commit()

	def tearDown(self):
		frappe.set_user("Administrator")
		for event in (self.event_old.name, self.event_new.name):
			frappe.db.delete(
				"Energy Point Log",
				{"reference_doctype": "Events", "reference_name": event},
			)
			if frappe.db.exists("Events Metadata", {"event": event}):
				name = frappe.db.exists("Events Metadata", {"event": event})
				frappe.delete_doc("Events Metadata", name, ignore_permissions=True, force=True)
			if frappe.db.exists("Events", event):
				frappe.delete_doc("Events", event, ignore_permissions=True, force=True)
		for user in (self.user_a.name, self.user_b.name):
			if frappe.db.exists("User", user):
				frappe.db.delete("Has Role", {"parent": user})
				frappe.delete_doc("User", user, ignore_permissions=True, force=True)
		frappe.db.commit()

	def _ours(self, result):
		wanted = {self.event_new.name, self.event_old.name}
		return [row for row in result["actions"] if row["event_id"] in wanted]

	def test_guest_can_read_feed(self):
		frappe.set_user("Guest")
		result = get_public_actions(limit_start=0, limit=20)
		self.assertIn("actions", result)
		ids = {row["event_id"] for row in self._ours(result)}
		self.assertEqual(ids, {self.event_new.name, self.event_old.name})

	def test_card_fields_and_author_and_location(self):
		frappe.set_user("Guest")
		result = get_public_actions(limit_start=0, limit=20)
		by_id = {row["event_id"]: row for row in self._ours(result)}
		newer = by_id[self.event_new.name]
		self.assertEqual(newer["title"], "Newer action")
		self.assertEqual(newer["location"], "Bengaluru")
		self.assertEqual(newer["author"]["username"], self.user_b.username)
		self.assertEqual(newer["author"]["first_name"], "Bob")
		self.assertTrue(str(newer["author"]["user_image"]).endswith(f"/files/{self.user_b.username}.png"))
		self.assertNotIn("user", newer["author"])
		self.assertLessEqual(len(newer["description"]), 280)
		self.assertTrue(newer["description"].endswith("…"))
		self.assertEqual(newer.get("skills"), [])

		older = by_id[self.event_old.name]
		self.assertTrue(str(older["attachment1"]).endswith("/files/old.png"))
		self.assertEqual(older.get("skills"), [])

	def test_skills_from_energy_point_log(self):
		frappe.set_user("Administrator")
		log = frappe.get_doc(
			{
				"doctype": "Energy Point Log",
				"user": self.user_b.name,
				"type": "Auto",
				"reverted": 0,
				"points": 10,
				"reference_doctype": "Events",
				"reference_name": self.event_new.name,
				"badge": "Data Orientation",
				"reason": "test skill",
			}
		)
		log.flags.ignore_permissions = True
		log.flags.ignore_mandatory = True
		log.insert()
		frappe.db.commit()

		frappe.set_user("Guest")
		result = get_public_actions(limit_start=0, limit=20)
		by_id = {row["event_id"]: row for row in self._ours(result)}
		newer = by_id[self.event_new.name]
		self.assertEqual(
			newer["skills"],
			[{"name": "Data Orientation", "label": "Data Orientation"}],
		)
		older = by_id[self.event_old.name]
		self.assertEqual(older["skills"], [])

	def test_order_newest_date_first(self):
		frappe.set_user("Guest")
		result = get_public_actions(limit_start=0, limit=20)
		ids = [row["event_id"] for row in self._ours(result)]
		self.assertEqual(ids, [self.event_new.name, self.event_old.name])

	def test_pagination(self):
		frappe.set_user("Guest")
		first = get_public_actions(limit_start=0, limit=1)
		self.assertEqual(len(first["actions"]), 1)
		self.assertEqual(first["actions"][0]["event_id"], self.event_new.name)

		second = get_public_actions(limit_start=1, limit=1)
		self.assertEqual(len(second["actions"]), 1)
		self.assertEqual(second["actions"][0]["event_id"], self.event_old.name)
