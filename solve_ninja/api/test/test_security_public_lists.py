# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Public lists never show phone numbers or emails. Everything is rolled back."""

import json
import re

import frappe

from solve_ninja.access import EMAIL, public_name
from solve_ninja.api import common, leaderboard
from solve_ninja.api import user as user_api
from solve_ninja.api.test.test_security_group2 import Group2TestCase
from solve_ninja.api.v1 import ninjas, samaaj_data


class TestPublicLists(Group2TestCase):
	def test_only_a_service_may_download_addresses(self):
		self.assertNotIn(samaaj_data.get_addresses, frappe.guest_methods)
		for user in ("Guest", self.me.name):
			frappe.set_user(user)
			with self.subTest(user=user), self.assertRaises(frappe.PermissionError):
				samaaj_data.get_addresses()

	def test_a_service_still_gets_addresses(self):
		frappe.set_user("Administrator")
		with self.request():
			frappe.form_dict.event_id = "no-such-event"
			self.assertEqual(samaaj_data.get_addresses().status_code, 200)

	def test_ninja_list_has_no_numbers_or_emails(self):
		frappe.db.set_value("User", self.me.name, {"full_name": self.me.mobile_no, "verified_by": "Administrator"})
		frappe.set_user("Guest")
		rows = user_api.get_ninjas()
		mine = next(row for row in rows if row.username == self.me.username)
		self.assertEqual((mine.full_name, mine.verified_by), ("Solve Ninja", True))
		for row in rows:
			for value in (row.full_name, row.username, str(row.verified_by)):
				self.assertFalse(EMAIL.search(value or ""))
			self.assertFalse(re.search(r"\d{10}", row.full_name))

	def test_nobody_gets_every_member_at_once(self):
		def listing(**page):
			return json.loads(ninjas.get_ninja_listing(**page).get_data(as_text=True))["data"]["result"]

		frappe.set_user("Guest")
		for call in (user_api.get_ninjas, leaderboard.search_users_, common.search_users_, listing):
			for page in ({"page_length": 100000}, {"page_length": "abc", "start": -1}, {"page_length": -5}, {}):
				with self.subTest(call=call.__name__, page=page):
					self.assertTrue(0 < len(call(**page)) <= 100)

	def test_pages_do_not_overlap(self):
		# Many members were imported together and share a creation time.
		names = frappe.get_all("User", {"name": ["not in", ["Administrator", "Guest"]]}, pluck="name", limit=30, order_by="creation asc")
		frappe.db.set_value("User", {"name": ["in", names]}, "creation", "2000-01-01", update_modified=False)
		frappe.set_user("Guest")
		for call in (user_api.get_ninjas, leaderboard.search_users_, common.search_users_):
			with self.subTest(call=call.__name__):
				first, second = (call(page_length=5, start=start) for start in (0, 5))
				whole = call(page_length=10)
				self.assertEqual([row.username for row in first + second], [row.username for row in whole])

	def test_ordinary_names_are_kept(self):
		for name in ("Asha K", "Ninja 2024", "ஆஷா"):
			self.assertEqual(public_name(name), name)
		for name in ("9876543210", "+91 98765 43210", "a@b.org"):
			self.assertEqual(public_name(name), "Solve Ninja")
