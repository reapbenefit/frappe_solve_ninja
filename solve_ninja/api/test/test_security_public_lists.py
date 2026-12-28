# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Public lists never show phone numbers or emails. Everything is rolled back."""

import re

import frappe

from solve_ninja.access import EMAIL, public_name
from solve_ninja.api import user as user_api
from solve_ninja.api.test.test_security_group2 import Group2TestCase
from solve_ninja.api.v1 import samaaj_data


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

	def test_ordinary_names_are_kept(self):
		for name in ("Asha K", "Ninja 2024", "ஆஷா"):
			self.assertEqual(public_name(name), name)
		for name in ("9876543210", "+91 98765 43210", "a@b.org"):
			self.assertEqual(public_name(name), "Solve Ninja")
