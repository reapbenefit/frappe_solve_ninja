# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from solve_ninja.api.profile import get_user_profile
from solve_ninja.api.profile_edit import (
	add_education,
	add_experience,
	add_interest,
	delete_education,
	delete_experience,
	delete_interest,
	update_education,
	update_experience,
	update_interest,
	update_my_profile,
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
	if not frappe.db.exists("Ninja Profile", doc.name):
		frappe.get_doc({"doctype": "Ninja Profile", "user": doc.name}).insert(
			ignore_permissions=True
		)
	frappe.db.commit()
	return doc


def _ensure_state(name="Karnataka"):
	if not frappe.db.exists("Samaaja States", name):
		frappe.get_doc({"doctype": "Samaaja States", "state_name": name}).insert(
			ignore_permissions=True
		)
		frappe.db.commit()
	return name


class TestProfileEdit(IntegrationTestCase):
	def setUp(self):
		self.owner = _make_user("pe-owner")
		self.other = _make_user("pe-other")
		self.state = _ensure_state("Karnataka")
		frappe.set_user(self.owner.name)

	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")
		for user in (getattr(self, "owner", None) and self.owner.name, getattr(self, "other", None) and self.other.name):
			if not user:
				continue
			if frappe.db.exists("User Metadata", user):
				frappe.delete_doc("User Metadata", user, ignore_permissions=True, force=True)
			if frappe.db.exists("Ninja Profile", user):
				frappe.delete_doc("Ninja Profile", user, ignore_permissions=True, force=True)
			if frappe.db.exists("User", user):
				frappe.db.delete("Has Role", {"parent": user})
				frappe.delete_doc("User", user, ignore_permissions=True, force=True)
		frappe.db.commit()

	def test_guest_rejected(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			update_my_profile({"bio": "nope"})

	def test_update_my_profile_allowlisted_fields(self):
		result = update_my_profile(
			{
				"first_name": "Ada",
				"last_name": "Lovelace",
				"bio": "Builder",
				"tagline": "Solving locally",
				"user_image": "/files/avatar.png",
				"banner_image": "/files/banner.png",
				"city": "Bengaluru",
				"state": self.state,
			}
		)
		self.assertEqual(result["first_name"], "Ada")
		self.assertEqual(result["last_name"], "Lovelace")
		self.assertEqual(result["full_name"], "Ada Lovelace")
		self.assertEqual(result["bio"], "Builder")
		self.assertEqual(result["tagline"], "Solving locally")
		self.assertEqual(result["city"], "Bengaluru")
		self.assertEqual(result["state"], self.state)
		self.assertTrue(str(result["user_image"]).endswith("/files/avatar.png"))

		# headline must remain untouched by profile edit
		self.assertNotEqual(
			frappe.db.get_value("User", self.owner.name, "headline"), "Solving locally"
		)

		# Unknown fields ignored (no throw when allowlisted also present)
		update_my_profile({"bio": "Still builder", "headline": "should-not-apply"})
		self.assertEqual(frappe.db.get_value("User", self.owner.name, "bio"), "Still builder")
		self.assertNotEqual(
			frappe.db.get_value("User", self.owner.name, "headline"), "should-not-apply"
		)

	def test_mobile_city_then_profile_edit_overwrites_same_field(self):
		# Simulate mobile path writing User Metadata.city (metadata often
		# already exists from User insert hooks).
		frappe.set_user("Administrator")
		from solve_ninja.api.common import assign_city

		mysuru = assign_city(None, "Mysuru")
		if frappe.db.exists("User Metadata", self.owner.name):
			frappe.db.set_value("User Metadata", self.owner.name, "city", mysuru)
		else:
			doc = frappe.get_doc(
				{
					"doctype": "User Metadata",
					"user": self.owner.name,
					"city": mysuru,
				}
			)
			doc.insert(ignore_permissions=True)
		frappe.db.commit()

		frappe.set_user(self.owner.name)
		result = update_my_profile({"city": "Bengaluru"})
		self.assertEqual(result["city"], "Bengaluru")
		self.assertEqual(
			frappe.db.get_value("User Metadata", self.owner.name, "city"), "Bengaluru"
		)

	def test_experience_education_interest_crud(self):
		exp = add_experience(
			{
				"institution": "ReapBenefit",
				"role": "Fellow",
				"from_date": "2024-01-01",
				"to_date": "2024-12-31",
			}
		)
		self.assertEqual(exp["institution"], "ReapBenefit")
		self.assertTrue(exp["name"])

		exp2 = update_experience(exp["name"], {"role": "Lead"})
		self.assertEqual(exp2["role"], "Lead")

		edu = add_education(
			{
				"institution": "IIT",
				"field_of_study": "CS",
				"from_date": "2018-01-01",
			}
		)
		edu2 = update_education(edu["name"], {"field_of_study": "CSE"})
		self.assertEqual(edu2["field_of_study"], "CSE")

		interest = add_interest({"interest": "Water"})
		interest2 = update_interest(interest["name"], {"interest": "Waste"})
		self.assertEqual(interest2["interest"], "Waste")

		profile = get_user_profile(self.owner.username)
		self.assertEqual(profile.current_user.tagline, "")
		self.assertEqual(len(profile.experience), 1)
		self.assertEqual(profile.experience[0]["role"], "Lead")
		self.assertEqual(len(profile.education), 1)
		self.assertEqual(profile.education[0]["field_of_study"], "CSE")
		self.assertEqual(len(profile.interests), 1)
		self.assertEqual(profile.interests[0]["interest"], "Waste")

		delete_experience(exp["name"])
		delete_education(edu["name"])
		delete_interest(interest["name"])

		profile = get_user_profile(self.owner.username)
		self.assertEqual(profile.experience, [])
		self.assertEqual(profile.education, [])
		self.assertEqual(profile.interests, [])

	def test_cannot_edit_other_users_rows(self):
		exp = add_experience({"institution": "Org", "role": "Intern"})
		frappe.set_user(self.other.name)
		with self.assertRaises(frappe.DoesNotExistError):
			update_experience(exp["name"], {"role": "Hacker"})
		with self.assertRaises(frappe.DoesNotExistError):
			delete_experience(exp["name"])

	def test_get_user_profile_includes_portfolio_after_edit(self):
		update_my_profile({"tagline": "Local changemaker", "bio": "Hello"})
		add_interest({"interest": "Climate"})
		profile = get_user_profile(self.owner.username)
		self.assertEqual(profile.current_user.tagline, "Local changemaker")
		self.assertEqual(profile.current_user.bio, "Hello")
		self.assertEqual(profile.interests[0]["interest"], "Climate")
