# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import cint

from solve_ninja.api.events_metadata import (
	get_or_create_metadata,
	get_project_views_for_user,
	record_action_view,
)


def _make_user(prefix):
	email = f"{prefix}-{frappe.generate_hash(length=8)}@solveninja.org"
	username = f"u{frappe.generate_hash(length=8)}"
	doc = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": prefix,
			"username": username,
			"send_welcome_email": 0,
			"user_type": "Website User",
		}
	)
	doc.insert(ignore_permissions=True)
	frappe.db.commit()
	return doc


def _make_event(user_name, title="Viewed action"):
	doc = frappe.get_doc(
		{
			"doctype": "Events",
			"title": title,
			"description": "Action view test",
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


class TestActionViews(IntegrationTestCase):
	def setUp(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")
		self.owner = _make_user("viewowner")
		self.viewer = _make_user("viewviewer")
		self.event = _make_event(self.owner.name)
		get_or_create_metadata(self.event.name, user=self.owner.name)
		frappe.db.commit()

	def tearDown(self):
		frappe.set_user("Administrator")
		name = self.event.name
		frappe.db.delete("Energy Point Log", {"reference_doctype": "Events", "reference_name": name})
		if frappe.db.exists("Events Metadata", {"event": name}):
			meta = frappe.db.exists("Events Metadata", {"event": name})
			frappe.delete_doc("Events Metadata", meta, ignore_permissions=True, force=True)
		if frappe.db.exists("Events", name):
			frappe.delete_doc("Events", name, ignore_permissions=True, force=True)
		for user in (self.owner.name, self.viewer.name):
			if frappe.db.exists("Ninja Profile", user):
				frappe.delete_doc("Ninja Profile", user, ignore_permissions=True, force=True)
			if frappe.db.exists("User Metadata", user):
				frappe.delete_doc("User Metadata", user, ignore_permissions=True, force=True)
			frappe.db.delete("Has Role", {"parent": user})
			if frappe.db.exists("User", user):
				frappe.delete_doc("User", user, ignore_permissions=True, force=True)
		frappe.db.commit()

	def test_guest_view_increments(self):
		frappe.set_user("Guest")
		first = record_action_view(event=self.event.name)
		self.assertTrue(first["counted"])
		self.assertEqual(first["view_count"], 1)
		second = record_action_view(event_id=self.event.name)
		self.assertTrue(second["counted"])
		self.assertEqual(second["view_count"], 2)

	def test_other_user_increments(self):
		frappe.set_user(self.viewer.name)
		result = record_action_view(event=self.event.name)
		self.assertTrue(result["counted"])
		self.assertEqual(result["views"], 1)

	def test_owner_does_not_increment(self):
		frappe.set_user(self.owner.name)
		result = record_action_view(event=self.event.name)
		self.assertFalse(result["counted"])
		self.assertEqual(result["view_count"], 0)

	def test_project_views_on_ninja_profile(self):
		# Ensure Ninja Profile exists (User insert usually creates it).
		if not frappe.db.exists("Ninja Profile", self.owner.name):
			frappe.get_doc({"doctype": "Ninja Profile", "user": self.owner.name}).insert(
				ignore_permissions=True
			)
			frappe.db.commit()

		frappe.set_user("Guest")
		record_action_view(event=self.event.name)
		record_action_view(event=self.event.name)
		self.assertEqual(get_project_views_for_user(self.owner.name), 2)
		self.assertEqual(
			cint(frappe.db.get_value("Ninja Profile", self.owner.name, "project_views")),
			2,
		)
