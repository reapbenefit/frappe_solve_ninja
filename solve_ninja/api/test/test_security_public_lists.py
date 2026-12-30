# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Public lists never show phone numbers or emails. Everything is rolled back."""

import json
import re

import frappe

from solve_ninja.access import EMAIL, hide_contact_names, is_contact_username, name_without_contacts, public_name
from solve_ninja.api import common, leaderboard
from solve_ninja.api import user as user_api
from solve_ninja.api.test.test_security_group2 import Group2TestCase
from solve_ninja.api.marketplace_utils import fetch_authors
from solve_ninja.api.v1 import leaderboard as leaderboard_v1
from solve_ninja.api.v1 import marketplace, mentor, ninja_query_utils, ninjas, samaaj_data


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

	def new_member(self, **values):
		mobile = "91" + str(6000000000 + int(frappe.generate_hash(length=7), 16))
		doc = {"doctype": "User", "email": f"{mobile}@solveninja.org", "mobile_no": mobile, "send_welcome_email": 0}
		frappe.set_user("Administrator")
		user = frappe.get_doc({**doc, "first_name": mobile, **values}).insert(ignore_permissions=True)
		return user.reload(), mobile

	def test_a_new_member_never_gets_a_number_as_name(self):
		user, mobile = self.new_member()
		self.assertEqual((user.first_name, user.full_name), ("Solve Ninja", "Solve Ninja"))
		self.assertTrue(user.username.startswith("solveninja-"))
		for doctype, field in (("User Metadata", "full_name"), ("Ninja Profile", "ninja_name")):
			with self.subTest(doctype=doctype):
				self.assertNotIn(mobile, str(frappe.db.get_value(doctype, user.name, field)))
		for number in (mobile[2:], f"+91 {mobile[2:7]} {mobile[7:]}", f"{mobile[2:]}@solveninja.org"):
			with self.subTest(number=number):
				user, _ = self.new_member(first_name=number)
				self.assertEqual(user.full_name, "Solve Ninja")
				self.assertFalse(is_contact_username(user.username))

	def test_the_rest_of_the_name_is_kept(self):
		user, mobile = self.new_member(first_name="Asha 9876543210", last_name="K")
		self.assertEqual(user.full_name, "Asha K")
		self.assertTrue(user.username.startswith("asha-k-"))
		user, _ = self.new_member(first_name="98765", last_name="43210")
		self.assertEqual(user.full_name, "Solve Ninja")

	def test_saving_an_old_member_repairs_the_name(self):
		user, mobile = self.new_member(first_name="Asha")
		for old in (
			{"first_name": mobile, "full_name": mobile, "username": f"{mobile}-abc123"},
			{"first_name": "Asha", "full_name": "Asha", "username": f"{mobile}-abc123"},
			{"first_name": "Asha", "full_name": "Asha", "username": "asha@gmailcom-abc123"},
		):
			with self.subTest(old=old["username"]):
				frappe.db.set_value("User", user.name, old)
				doc = frappe.get_doc("User", user.name)
				doc.save(ignore_permissions=True)
				doc.reload()
				self.assertNotIn(mobile, doc.full_name + doc.username)
				self.assertFalse(is_contact_username(doc.username))

	def test_an_ordinary_member_is_left_alone(self):
		user, _ = self.new_member(first_name="Asha", last_name="K")
		before = (user.first_name, user.last_name, user.username)
		user.save(ignore_permissions=True)
		user.reload()
		self.assertEqual((user.first_name, user.last_name, user.username), before)

	def test_whatsapp_cannot_replace_a_name_with_a_number(self):
		user, mobile = self.new_member(first_name="Asha")
		with self.request():
			frappe.local.form_dict = frappe._dict(mobile=mobile, first_name=mobile)
			self.assertEqual(common.update_user().status_code, 200)
		self.assertEqual(
			frappe.db.get_value("User", user.name, ["first_name", "username"]), ("Asha", user.username)
		)

	def test_public_lists_hide_old_numbers(self):
		mobile = "919876543210"
		frappe.db.set_value("User", self.me.name, {"full_name": mobile, "first_name": mobile, "username": f"{mobile}-abc123"})
		frappe.db.set_value("User Metadata", self.me.name, "publish_status", "Publish")
		author = fetch_authors([self.me.name])[self.me.name]
		self.assertEqual((author.full_name, author.first_name, author.username), ("Solve Ninja", "Solve Ninja", ""))
		frappe.set_user("Guest")
		rows = {
			"directory": json.dumps(json.loads(ninjas.get_ninja_listing(search=mobile).get_data(as_text=True))["data"]["result"]),
			"names": json.dumps(user_api.get_ninjas(), default=str),
			"search": json.dumps(common.search_users_(json.dumps({"ninja": mobile})), default=str),
			"leaderboard": json.dumps(leaderboard.search_users_(json.dumps({"ninja": mobile})), default=str),
		}
		for name, text in rows.items():
			with self.subTest(list=name):
				self.assertNotIn(mobile, text)
		self.assertIn("Solve Ninja", rows["directory"])

	def test_every_other_list_works_and_hides_old_numbers(self):
		mobile = "919876543210"
		org = frappe.get_all("User Organization", pluck="name", limit=1)[0]
		self.event(self.me.name)
		frappe.db.set_value("Events", {"user": self.me.name}, "date_of_action", frappe.utils.now_datetime())
		frappe.db.set_value("User", self.me.name, {"full_name": mobile, "username": f"{mobile}-abc123"})
		flags = {"publish_status": "Publish", "is_ninja_in_focus": 1, "is_mentor": 1, "is_city_chapter_lead": 1, "org_id": org}
		frappe.db.set_value("User Metadata", self.me.name, flags)
		frappe.set_user("Guest")
		pages = {
			"focus": marketplace.get_ninjas_in_focus,
			"mentors": mentor.get_mentors,
			"chapter leads": mentor.get_chapter_lead,
			"homepage": lambda: leaderboard_v1.get_top_reviewed_users(page_length=100, days=3650),
		}
		for name, call in pages.items():
			with self.subTest(list=name):
				reply = call()
				self.assertEqual(reply.status_code, 200)
				text = reply.get_data(as_text=True)
				self.assertNotIn(mobile, text)
				if name != "homepage":  # the newest are first there, so this member is on the page
					self.assertIn("Solve Ninja", text)
		for name, rows in (
			("organisation top", ninja_query_utils.fetch_top_ninjas_by_org([org], 30)),
			("organisation members", ninja_query_utils.fetch_organization_ninjas({"organization": org})),
			("campaigns", leaderboard.get_campaigns()),
		):
			with self.subTest(list=name):
				rows = [{key: value for key, value in row.items() if key != "name"} for row in rows] if isinstance(rows, list) else rows
				text = json.dumps(rows, default=str)
				self.assertNotIn(mobile, text)
				if name != "campaigns":
					self.assertIn("Solve Ninja", text)

	def test_name_helpers(self):
		for name, left in (("Asha", "Asha"), ("9876543210", ""), ("Asha (98765 43210)", "Asha"), ("a@b.org", ""), (None, "")):
			with self.subTest(name=name):
				self.assertEqual(name_without_contacts(name), left)
		for username, contact in (("asha-12ab34", False), ("ninja2024-123456", True), ("919876543210-ab", True), ("a@gmailcom-x", True), (None, False)):
			with self.subTest(username=username):
				self.assertEqual(is_contact_username(username), contact)
		row = {"full_name": None, "username": "asha-12ab34"}
		self.assertEqual(hide_contact_names([dict(row)]), [row])
