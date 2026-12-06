# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from solve_ninja.api.events_metadata import (
	get_public_pins,
	pin_event,
	unpin_event,
	update_event,
)
from solve_ninja.api.profile import get_user_profile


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


def _make_event(user_name, title="Test action"):
	doc = frappe.get_doc(
		{
			"doctype": "Events",
			"title": title,
			"description": "Original description",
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


class TestEventsMetadata(IntegrationTestCase):
	def setUp(self):
		self.owner = _make_user("em-owner")
		self.other = _make_user("em-other")
		frappe.set_user("Administrator")
		self.event = _make_event(self.owner.name, title="Owner action")
		frappe.set_user(self.owner.name)

	def tearDown(self):
		frappe.set_user("Administrator")
		for name in (self.event.name,):
			if frappe.db.exists("Events Metadata", name):
				frappe.delete_doc("Events Metadata", name, ignore_permissions=True, force=True)
			if frappe.db.exists("Events", name):
				frappe.delete_doc("Events", name, ignore_permissions=True, force=True)
		for user in (self.owner.name, self.other.name):
			if frappe.db.exists("Ninja Profile", user):
				frappe.delete_doc("Ninja Profile", user, ignore_permissions=True, force=True)
			if frappe.db.exists("User", user):
				frappe.db.delete("Has Role", {"parent": user})
				frappe.delete_doc("User", user, ignore_permissions=True, force=True)
		frappe.db.commit()

	def test_owner_can_edit_allowlisted_fields_and_location(self):
		result = update_event(
			self.event.name,
			{
				"title": "Updated title",
				"description": "Updated description",
				"attachment1": "/files/one.png",
				"attachment2": "",
				"date_of_action": "2026-01-15 10:00:00",
				"location": "Bengaluru",
			},
		)
		self.assertEqual(result["title"], "Updated title")
		self.assertEqual(result["description"], "Updated description")
		self.assertEqual(result["attachment1"], "/files/one.png")
		self.assertIn(result.get("attachment2") or "", ("", None))
		self.assertEqual(result["location"], "Bengaluru")

		row = frappe.db.get_value(
			"Events",
			self.event.name,
			["title", "description", "attachment1", "attachment2"],
			as_dict=True,
		)
		self.assertEqual(row.title, "Updated title")
		self.assertEqual(row.attachment1, "/files/one.png")
		meta = frappe.db.get_value(
			"Events Metadata", self.event.name, ["location", "user"], as_dict=True
		)
		self.assertEqual(meta.location, "Bengaluru")
		self.assertEqual(meta.user, self.owner.name)

	def test_non_owner_cannot_edit(self):
		frappe.set_user(self.other.name)
		with self.assertRaises(frappe.PermissionError):
			update_event(self.event.name, {"title": "Hacked"})

	def test_cannot_change_user_or_highlight_via_allowlist(self):
		update_event(
			self.event.name,
			{
				"title": "Still mine",
				"user": self.other.name,
				"highlight": 1,
			},
		)
		row = frappe.db.get_value(
			"Events", self.event.name, ["user", "title", "highlight"], as_dict=True
		)
		self.assertEqual(row.user, self.owner.name)
		self.assertEqual(row.title, "Still mine")
		# highlight ignored (not on allowlist); value unchanged from insert default
		self.assertFalse(cint_safe(row.highlight))

	def test_pin_unpin_idempotent_and_rejects_other_user(self):
		r1 = pin_event(self.event.name)
		self.assertTrue(r1["pinned"])
		r2 = pin_event(self.event.name)
		self.assertTrue(r2["pinned"])
		self.assertEqual(
			frappe.db.count("Events Metadata", {"event": self.event.name, "grid_pinned": 1}),
			1,
		)

		u = unpin_event(self.event.name)
		self.assertFalse(u["pinned"])
		u2 = unpin_event(self.event.name)
		self.assertFalse(u2["pinned"])

		pin_event(self.event.name)
		frappe.set_user(self.other.name)
		with self.assertRaises(frappe.PermissionError):
			pin_event(self.event.name)
		with self.assertRaises(frappe.PermissionError):
			unpin_event(self.event.name)

	def test_many_pins_and_get_public_pins(self):
		frappe.set_user("Administrator")
		e2 = _make_event(self.owner.name, title="Second action")
		frappe.set_user(self.owner.name)
		try:
			pin_event(self.event.name)
			pin_event(e2.name)
			# Store location for grid
			update_event(self.event.name, {"location": "Mysuru"})

			pins = get_public_pins(username=self.owner.username)
			self.assertEqual(len(pins["pins"]), 2)
			ids = {p["event_id"] for p in pins["pins"]}
			self.assertEqual(ids, {self.event.name, e2.name})
			# No email/phone in public payload
			for p in pins["pins"]:
				self.assertNotIn("email", p)
				self.assertNotIn("phone", p)
				self.assertNotIn("user", p)

			# Guest allowed
			frappe.set_user("Guest")
			guest_pins = get_public_pins(username=self.owner.username)
			self.assertEqual(len(guest_pins["pins"]), 2)
		finally:
			frappe.set_user("Administrator")
			if frappe.db.exists("Events Metadata", e2.name):
				frappe.delete_doc("Events Metadata", e2.name, ignore_permissions=True, force=True)
			if frappe.db.exists("Events", e2.name):
				frappe.delete_doc("Events", e2.name, ignore_permissions=True, force=True)

	def test_profile_includes_is_pinned_and_metadata_location(self):
		pin_event(self.event.name)
		update_event(self.event.name, {"location": "Hubli"})
		profile = get_user_profile(self.owner.username)
		matched = [a for a in profile.actions if a.event_id == self.event.name]
		self.assertEqual(len(matched), 1)
		self.assertTrue(matched[0].is_pinned)
		self.assertEqual(matched[0].metadata_location, "Hubli")

	def test_guest_rejected_on_writes(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			update_event(self.event.name, {"title": "Nope"})
		with self.assertRaises(frappe.PermissionError):
			pin_event(self.event.name)
		with self.assertRaises(frappe.PermissionError):
			unpin_event(self.event.name)


def cint_safe(value):
	try:
		return int(value or 0)
	except Exception:
		return 0
