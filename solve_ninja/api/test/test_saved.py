# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from solve_ninja.api.v1 import saved as saved_api


def _make_user(email_prefix):
	email = f"{email_prefix}-{frappe.generate_hash(length=8)}@solveninja.org"
	username = f"u{frappe.generate_hash(length=8)}"
	doc = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": email_prefix,
			"username": username,
			"send_welcome_email": 0,
			"user_type": "Website User",
		}
	)
	doc.insert(ignore_permissions=True)
	if not frappe.db.exists("Ninja Profile", doc.name):
		frappe.get_doc({"doctype": "Ninja Profile", "user": doc.name}).insert(
			ignore_permissions=True
		)
	frappe.db.commit()
	return doc


def _make_action(user_name, title="Saved test action"):
	doc = frappe.get_doc(
		{
			"doctype": "Events",
			"title": title,
			"description": "Action for saved shelf tests",
			"user": user_name,
			"hours_invested": 1,
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.flags.ignore_links = True
	doc.insert()
	frappe.db.commit()
	return doc


def _make_solve_event(title="Saved test meetup"):
	doc = frappe.get_doc(
		{
			"doctype": "Solve Event",
			"title": title,
			"description": "Meetup for saved shelf tests",
			"start_date_time": "2026-06-01 10:00:00",
			"end_date_time": "2026-06-01 12:00:00",
			"city": "Bengaluru",
			"mode": "Offline",
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.flags.ignore_links = True
	doc.insert()
	frappe.db.commit()
	return doc


class TestSavedItem(IntegrationTestCase):
	def setUp(self):
		self.owner = _make_user("saved-owner")
		self.viewer = _make_user("saved-viewer")
		frappe.set_user("Administrator")
		self.action = _make_action(self.owner.name, title="Owner milestone")
		self.meetup = _make_solve_event(title="Community meetup")
		frappe.set_user(self.viewer.name)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.delete("Saved Item", {"user": ["in", [self.viewer.name, self.owner.name]]})
		for name in (self.action.name,):
			if name and name != "__deleted__":
				frappe.db.delete(
					"Energy Point Log",
					{"reference_doctype": "Events", "reference_name": name},
				)
			if frappe.db.exists("Events Metadata", {"event": name}):
				meta = frappe.db.get_value("Events Metadata", {"event": name}, "name")
				if meta:
					frappe.delete_doc("Events Metadata", meta, ignore_permissions=True, force=True)
			if frappe.db.exists("Events", name):
				frappe.delete_doc("Events", name, ignore_permissions=True, force=True)
		if frappe.db.exists("Solve Event", self.meetup.name):
			frappe.delete_doc("Solve Event", self.meetup.name, ignore_permissions=True, force=True)
		for user in (self.owner.name, self.viewer.name):
			if frappe.db.exists("Ninja Profile", user):
				frappe.delete_doc("Ninja Profile", user, ignore_permissions=True, force=True)
			if frappe.db.exists("User", user):
				frappe.db.delete("Has Role", {"parent": user})
				frappe.delete_doc("User", user, ignore_permissions=True, force=True)
		frappe.db.commit()

	def test_save_action_and_event_idempotent(self):
		r1 = saved_api.save(item_type="action", item_id=self.action.name)
		self.assertTrue(r1["saved"])
		self.assertEqual(r1["item_type"], "action")
		r2 = saved_api.save(item_type="action", item_id=self.action.name)
		self.assertTrue(r2["saved"])
		self.assertEqual(
			frappe.db.count(
				"Saved Item",
				{"user": self.viewer.name, "item_type": "action", "item_id": self.action.name},
			),
			1,
		)

		e1 = saved_api.save(item_type="event", item_id=self.meetup.name)
		self.assertTrue(e1["saved"])
		e2 = saved_api.save(item_type="event", item_id=self.meetup.name)
		self.assertTrue(e2["saved"])
		self.assertEqual(
			frappe.db.count(
				"Saved Item",
				{"user": self.viewer.name, "item_type": "event", "item_id": self.meetup.name},
			),
			1,
		)

	def test_is_saved_and_unsave(self):
		self.assertFalse(
			saved_api.is_saved(item_type="action", item_id=self.action.name)["is_saved"]
		)
		saved_api.save(item_type="action", item_id=self.action.name)
		self.assertTrue(
			saved_api.is_saved(item_type="action", item_id=self.action.name)["is_saved"]
		)

		u1 = saved_api.unsave(item_type="action", item_id=self.action.name)
		self.assertFalse(u1["saved"])
		self.assertFalse(
			frappe.db.exists(
				"Saved Item",
				{"user": self.viewer.name, "item_type": "action", "item_id": self.action.name},
			)
		)
		u2 = saved_api.unsave(item_type="action", item_id=self.action.name)
		self.assertFalse(u2["saved"])

	def test_list_hydrates_both_types_and_filters(self):
		saved_api.save(item_type="action", item_id=self.action.name)
		saved_api.save(item_type="event", item_id=self.meetup.name)

		all_items = saved_api.list_saved()
		types = {row["item_type"] for row in all_items["items"]}
		self.assertEqual(types, {"action", "event"})
		by_id = {row["item_id"]: row for row in all_items["items"]}
		self.assertEqual(by_id[self.action.name]["title"], "Owner milestone")
		self.assertEqual(by_id[self.meetup.name]["title"], "Community meetup")
		self.assertIn("username", by_id[self.action.name]["author"])
		self.assertEqual(by_id[self.action.name].get("skills"), [])
		self.assertEqual(by_id[self.meetup.name].get("skills"), [])

		only_actions = saved_api.list_saved(item_type="action")
		self.assertTrue(all(r["item_type"] == "action" for r in only_actions["items"]))
		only_events = saved_api.list_saved(item_type="event")
		self.assertTrue(all(r["item_type"] == "event" for r in only_events["items"]))

	def test_list_saved_action_includes_skills(self):
		frappe.set_user("Administrator")
		log = frappe.get_doc(
			{
				"doctype": "Energy Point Log",
				"user": self.owner.name,
				"type": "Auto",
				"reverted": 0,
				"points": 10,
				"reference_doctype": "Events",
				"reference_name": self.action.name,
				"badge": "Data Orientation",
				"reason": "saved shelf skill",
			}
		)
		log.flags.ignore_permissions = True
		log.flags.ignore_mandatory = True
		log.insert()
		frappe.db.commit()

		frappe.set_user(self.viewer.name)
		saved_api.save(item_type="action", item_id=self.action.name)
		result = saved_api.list_saved(item_type="action")
		by_id = {row["item_id"]: row for row in result["items"]}
		self.assertEqual(
			by_id[self.action.name]["skills"],
			[{"name": "Data Orientation", "label": "Data Orientation"}],
		)

	def test_list_omits_deleted_targets(self):
		action_name = self.action.name
		saved_api.save(item_type="action", item_id=action_name)
		frappe.set_user("Administrator")
		frappe.delete_doc("Events", action_name, ignore_permissions=True, force=True)
		frappe.db.commit()
		self.action = frappe._dict(name=action_name)  # tearDown checks exists

		frappe.set_user(self.viewer.name)
		result = saved_api.list_saved(item_type="action")
		self.assertEqual(result["items"], [])

	def test_guest_rejected_and_missing_target(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			saved_api.save(item_type="action", item_id=self.action.name)
		with self.assertRaises(frappe.PermissionError):
			saved_api.list_saved()

		frappe.set_user(self.viewer.name)
		with self.assertRaises(frappe.DoesNotExistError):
			saved_api.save(item_type="action", item_id="no-such-event-xyz")

	def test_list_is_private_to_session_user(self):
		saved_api.save(item_type="action", item_id=self.action.name)
		frappe.set_user(self.owner.name)
		# owner has no saves
		result = saved_api.list_saved()
		self.assertEqual(result["items"], [])
		# but can save own action
		own = saved_api.save(item_type="action", item_id=self.action.name)
		self.assertTrue(own["saved"])
		result = saved_api.list_saved()
		self.assertEqual(len(result["items"]), 1)
