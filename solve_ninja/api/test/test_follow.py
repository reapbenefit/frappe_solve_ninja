# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from solve_ninja.api.follow import follow_user, is_following, unfollow_user
from solve_ninja.api.profile import get_user_profile
from solve_ninja.doc_events.follow import get_follow_counts, recount_all_follow_counts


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
	# User.after_insert creates Ninja Profile; ensure it exists for tests.
	if not frappe.db.exists("Ninja Profile", doc.name):
		frappe.get_doc({"doctype": "Ninja Profile", "user": doc.name}).insert(
			ignore_permissions=True
		)
	frappe.db.commit()
	return doc


class TestFollow(IntegrationTestCase):
	def setUp(self):
		self.source = _make_user("follow-src")
		self.target = _make_user("follow-tgt")
		self.other = _make_user("follow-oth")
		frappe.set_user(self.source.name)

	def tearDown(self):
		frappe.set_user("Administrator")
		for user in (self.source.name, self.target.name, self.other.name):
			frappe.db.delete("Follow", {"source_user": user})
			frappe.db.delete("Follow", {"target_user": user})
			if frappe.db.exists("Ninja Profile", user):
				frappe.delete_doc("Ninja Profile", user, ignore_permissions=True, force=True)
			if frappe.db.exists("User", user):
				frappe.db.delete("Has Role", {"parent": user})
				frappe.delete_doc("User", user, ignore_permissions=True, force=True)
		frappe.db.commit()

	def test_follow_creates_row_and_increments_counts(self):
		result = follow_user(self.target.name)
		self.assertTrue(result["is_following"])
		self.assertEqual(result["followers_count"], 1)
		self.assertEqual(result["following_count"], 0)
		self.assertTrue(
			frappe.db.exists(
				"Follow",
				{"source_user": self.source.name, "target_user": self.target.name},
			)
		)
		self.assertEqual(get_follow_counts(self.target.name)["followers_count"], 1)
		self.assertEqual(get_follow_counts(self.source.name)["following_count"], 1)

	def test_follow_twice_is_idempotent(self):
		follow_user(self.target.name)
		result = follow_user(self.target.name)
		self.assertTrue(result["is_following"])
		self.assertEqual(result["followers_count"], 1)
		self.assertEqual(
			frappe.db.count(
				"Follow",
				{"source_user": self.source.name, "target_user": self.target.name},
			),
			1,
		)
		self.assertEqual(get_follow_counts(self.target.name)["followers_count"], 1)
		self.assertEqual(get_follow_counts(self.source.name)["following_count"], 1)

	def test_unfollow_decrements_and_never_below_zero(self):
		follow_user(self.target.name)
		result = unfollow_user(self.target.name)
		self.assertFalse(result["is_following"])
		self.assertEqual(result["followers_count"], 0)
		self.assertEqual(get_follow_counts(self.target.name)["followers_count"], 0)
		self.assertEqual(get_follow_counts(self.source.name)["following_count"], 0)

		# Idempotent unfollow stays at 0
		result = unfollow_user(self.target.name)
		self.assertFalse(result["is_following"])
		self.assertEqual(result["followers_count"], 0)
		self.assertEqual(get_follow_counts(self.target.name)["followers_count"], 0)

	def test_self_follow_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			follow_user(self.source.name)

	def test_follow_nonexistent_user_rejected(self):
		with self.assertRaises(frappe.DoesNotExistError):
			follow_user("no-such-user-xyz@example.com")

	def test_guest_rejected_on_all_endpoints(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			follow_user(self.target.name)
		with self.assertRaises(frappe.PermissionError):
			unfollow_user(self.target.name)
		with self.assertRaises(frappe.PermissionError):
			is_following(self.target.name)

	def test_source_user_always_session_user(self):
		# Even if somehow another identity were intended, session user is the source.
		follow_user(self.target.name)
		row = frappe.db.get_value(
			"Follow",
			{"target_user": self.target.name},
			["source_user", "target_user"],
			as_dict=True,
		)
		self.assertEqual(row.source_user, self.source.name)
		self.assertNotEqual(row.source_user, self.other.name)

	def test_is_following_and_profile_flag(self):
		self.assertFalse(is_following(self.target.name)["is_following"])
		follow_user(self.target.name)
		self.assertTrue(is_following(self.target.name)["is_following"])

		profile = get_user_profile(self.target.username)
		self.assertTrue(profile.current_user.is_following)
		self.assertEqual(profile.ninja_profile.followers_count, 1)
		self.assertEqual(profile.ninja_profile.following_count, 0)

	def test_follow_by_username(self):
		result = follow_user(self.target.username)
		self.assertTrue(result["is_following"])
		self.assertTrue(
			frappe.db.exists(
				"Follow",
				{"source_user": self.source.name, "target_user": self.target.name},
			)
		)

	def test_daily_recount_corrects_wrong_counter(self):
		follow_user(self.target.name)
		frappe.db.set_value(
			"Ninja Profile",
			self.target.name,
			"followers_count",
			99,
			update_modified=False,
		)
		frappe.db.set_value(
			"Ninja Profile",
			self.source.name,
			"following_count",
			99,
			update_modified=False,
		)
		recount_all_follow_counts()
		self.assertEqual(get_follow_counts(self.target.name)["followers_count"], 1)
		self.assertEqual(get_follow_counts(self.source.name)["following_count"], 1)
