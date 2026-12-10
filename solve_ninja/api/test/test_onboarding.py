# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from solve_ninja.api.onboarding import (
	MAX_ONBOARDING_INTERESTS,
	get_onboarding_interest_options,
	get_onboarding_interests_status,
	save_onboarding_interests,
)
from solve_ninja.patches.seed_milestone_themes import execute as seed_milestone_themes
from solve_ninja.solve_ninja.doctype.milestone_theme.milestone_theme import (
	clear_milestone_theme_cache,
)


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
	frappe.db.commit()
	return doc


class TestOnboardingInterests(IntegrationTestCase):
	def setUp(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")
		seed_milestone_themes()
		clear_milestone_theme_cache()
		self.user = _make_user("onboard")

	def tearDown(self):
		frappe.set_user("Administrator")
		clear_milestone_theme_cache()
		if getattr(self, "user", None) and frappe.db.exists("User", self.user.name):
			if frappe.db.exists("User Metadata", self.user.name):
				frappe.delete_doc(
					"User Metadata", self.user.name, ignore_permissions=True, force=True
				)
			if frappe.db.exists("Ninja Profile", self.user.name):
				frappe.delete_doc(
					"Ninja Profile", self.user.name, ignore_permissions=True, force=True
				)
			frappe.db.delete("Has Role", {"parent": self.user.name})
			frappe.delete_doc("User", self.user.name, ignore_permissions=True, force=True)
		frappe.db.commit()

	def test_guest_rejected(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			get_onboarding_interests_status()

	def test_status_incomplete_by_default(self):
		frappe.set_user(self.user.name)
		status = get_onboarding_interests_status()
		self.assertFalse(status["completed"])
		self.assertEqual(status["selected_themes"], [])

	def test_options_exclude_unsure(self):
		frappe.set_user(self.user.name)
		options = get_onboarding_interest_options()
		ids = [t["id"] for t in options["themes"]]
		self.assertIn("Waste & Cleanliness", ids)
		self.assertNotIn("Unsure", ids)
		self.assertEqual(options["max_selections"], MAX_ONBOARDING_INTERESTS)

	def test_save_themes_and_complete(self):
		frappe.set_user(self.user.name)
		result = save_onboarding_interests(
			themes=["Waste & Cleanliness", "Water & Flooding"]
		)
		self.assertTrue(result["completed"])
		self.assertFalse(result["just_exploring"])
		ids = [t["id"] for t in result["selected_themes"]]
		self.assertEqual(ids, ["Waste & Cleanliness", "Water & Flooding"])

		status = get_onboarding_interests_status()
		self.assertTrue(status["completed"])
		self.assertEqual(len(status["selected_themes"]), 2)

	def test_save_just_exploring(self):
		frappe.set_user(self.user.name)
		result = save_onboarding_interests(themes=["Waste & Cleanliness"], just_exploring=1)
		self.assertTrue(result["completed"])
		self.assertTrue(result["just_exploring"])
		self.assertEqual(result["selected_themes"], [])

	def test_skip_empty_completes(self):
		frappe.set_user(self.user.name)
		result = save_onboarding_interests(themes=[])
		self.assertTrue(result["completed"])
		self.assertEqual(result["selected_themes"], [])

	def test_max_three(self):
		frappe.set_user(self.user.name)
		with self.assertRaises(frappe.ValidationError):
			save_onboarding_interests(
				themes=[
					"Waste & Cleanliness",
					"Water & Flooding",
					"Roads & Safety",
					"Trees, Heat & Air",
				]
			)
