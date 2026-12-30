# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Personal data and other people's records must stay out of reach. Everything is rolled back."""

import inspect
import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe

from solve_ninja import access, hooks
from solve_ninja.api import auth, chatbot_single_message_action, common, conversational_record_action, events
from solve_ninja.api import leaderboard, profile, solve_event_registration
from solve_ninja.api import user as user_api
from solve_ninja.api.v1 import leaderboard as leaderboard_v1
from solve_ninja.api.v1 import solve_event
from solve_ninja.patches import restrict_personal_data_permissions
from solve_ninja.services.events_manager import EventsManager


def body(response):
	return json.loads(response.get_data()) if hasattr(response, "get_data") else response


class Group2TestCase(unittest.TestCase):
	def setUp(self):
		self.original_user = frappe.session.user
		commit = patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)
		self.addCleanup(self._restore)
		admins = frappe.get_all("Has Role", {"role": "System Manager", "parenttype": "User"}, pluck="parent")
		self.me, self.other = frappe.get_all(
			"User",
			{"enabled": 1, "mobile_no": ["is", "set"], "name": ["not in", [*admins, "Guest"]]},
			["name", "mobile_no", "username"],
			limit=2,
			order_by="creation asc",
		)
		self.service = next(n for n in admins if n != "Administrator" and frappe.db.get_value("User", n, "enabled"))

	def _restore(self):
		frappe.db.rollback()
		frappe.set_user(self.original_user)
		frappe.local.message_log = []

	def request(self, method="POST", headers=None, **data):
		frappe.local.form_dict = frappe._dict()
		request = SimpleNamespace(
			data=json.dumps(data).encode(), method=method, files={}, headers=headers or {}, args={}, form={}, host=""
		)
		return patch.object(frappe.local, "request", request, create=True)

	def event(self, user):
		required = ["type", "sub_type", "category", "subcategory", "description"]
		sample = frappe.get_all("Events", {f: ["is", "set"] for f in required}, required, limit=1)[0]
		doc = frappe.get_doc({"doctype": "Events", "title": "Security test", "user": user, **sample})
		doc.flags.ignore_permissions = doc.flags.ignore_mandatory = doc.flags.ignore_links = True
		doc.insert()
		return doc.name


class TestPersonalData(Group2TestCase):
	def test_public_lists_do_not_return_user_ids(self):
		frappe.set_user("Guest")
		with self.request():
			frappe.form_dict.update(username="a", search="a")
			results = {
				"ninjas": user_api.get_ninjas(page_length=5),
				"leaderboard": leaderboard.search_users_(page_length=5),
				"common": common.search_users_(page_length=5),
				"homepage": body(leaderboard_v1.get_top_reviewed_users(page_length=5, days=3650)),
			}
		for name, result in results.items():
			with self.subTest(name=name):
				text = frappe.as_json(result)
				self.assertGreater(len(text), 100)
				self.assertNotIn("@solveninja.org", text)
				self.assertNotIn(self.me.mobile_no, text)

	def test_full_profile_only_tells_others_the_number_is_registered(self):
		for user in ("Guest", self.me.name):
			frappe.set_user(user)
			with self.subTest(user=user), self.request(mobile=self.other.mobile_no):
				data = body(common.fetch_full_profile())["data"]
			self.assertTrue(data["registered"])
			self.assertEqual(data["mobile"], self.other.mobile_no)
			self.assertFalse(any(data.get(key) for key in ("full_name", "dob", "gender", "pin_code", "link", "name")))

	def test_full_profile_needs_a_mobile_number(self):
		frappe.set_user("Guest")
		for mobile in (None, "", "   "):
			with self.subTest(mobile=mobile), self.request(mobile=mobile):
				self.assertEqual(body(common.fetch_full_profile())["message"], "Mobile number is required")

	def test_full_profile_is_complete_for_the_owner_and_services(self):
		for user in (self.other.name, self.service):
			frappe.set_user(user)
			with self.subTest(user=user), self.request(mobile=self.other.mobile_no):
				self.assertTrue(body(common.fetch_full_profile())["data"]["full_name"])

	def test_lookups_by_mobile_are_for_the_owner(self):
		calls = (
			common.fetch_profile,
			common.get_action_count,
			common.update_user,
			user_api.get_contributions,
			user_api.get_ninja_profile,
		)
		for call in calls:
			frappe.set_user(self.me.name)
			with self.subTest(call=call.__name__), self.request(mobile=self.other.mobile_no):
				with self.assertRaises(frappe.PermissionError):
					call()
				# The same number hidden behind an own number in the form is refused too.
				frappe.form_dict.mobile = self.me.mobile_no
				with self.assertRaises(frappe.PermissionError):
					call()
		with self.request(mobile=self.me.mobile_no):
			frappe.form_dict.mobile = self.me.mobile_no
			self.assertLess(common.get_action_count().status_code, 400)

	def test_whatsapp_uses_the_secret_for_lookups_by_mobile(self):
		calls = (
			common.fetch_profile,
			common.get_action_count,
			common.update_user,
			user_api.get_contributions,
			user_api.get_ninja_profile,
		)
		number = self.other.mobile_no
		frappe.set_user("Guest")

		def ask(call, configured, headers):
			with patch.dict(frappe.local.conf, {"whatsapp_secret": configured}):
				with self.request(mobile=number, headers=headers):
					frappe.form_dict.update(mobile=number, gender=None)
					return call()

		for call in calls:
			self.assertIn(call, frappe.guest_methods)
			for configured, headers in (
				("right", {}),
				("right", {"X-Whatsapp-Secret": "wrong"}),
				("right", {"X-Whatsapp-Secret": ""}),
				("", {"X-Whatsapp-Secret": ""}),
				(None, {"X-Whatsapp-Secret": "None"}),
			):
				with self.subTest(call=call.__name__, configured=configured, headers=headers):
					with self.assertRaises(frappe.PermissionError):
						ask(call, configured, headers)
			with self.subTest(call=call.__name__, secret="right"):
				self.assertLess(ask(call, "right", {"X-Whatsapp-Secret": "right"}).status_code, 400)

	def test_stats_by_mobile(self):
		number = self.other.mobile_no
		script = lambda **data: user_api.get_ninja_stats(**data)  # noqa: E731
		for user in ("Guest", self.me.name):
			frappe.set_user(user)
			with patch.dict(frappe.local.conf, {"whatsapp_secret": "right"}):
				with self.subTest(user=user), self.request(mobile=number, headers={"X-Whatsapp-Secret": "wrong"}):
					self.assertRaises(frappe.PermissionError, script, mobile=number)
		frappe.set_user("Guest")
		with patch.dict(frappe.local.conf, {"whatsapp_secret": "right"}):
			with self.request(mobile=number, headers={"X-Whatsapp-Secret": "right"}):
				stats = script(mobile=number)
				self.assertTrue(stats["success"])
				self.assertIn(f"Rank: {stats['rank']}", stats["reply_text"])
				self.assertFalse(script(mobile="6000000000")["success"])
				self.assertFalse(script()["success"])

	def test_full_profile_is_complete_for_whatsapp_with_the_secret(self):
		frappe.set_user("Guest")
		for sent, complete in (("wrong", False), ("right", True)):
			with patch.dict(frappe.local.conf, {"whatsapp_secret": "right"}):
				with self.request(mobile=self.other.mobile_no, headers={"X-Whatsapp-Secret": sent}):
					data = body(common.fetch_full_profile())["data"]
			with self.subTest(sent=sent):
				self.assertEqual(bool(data.get("full_name")), complete)

	def test_event_list_shows_group_links_only_with_the_secret(self):
		event = frappe._dict(name="E1", title="T", wa_group_link="https://chat.example/x", venue_details="V", description=None)
		frappe.set_user("Guest")
		for sent, link in (("wrong", ""), ("right", event.wa_group_link)):
			with (
				self.subTest(sent=sent),
				patch.dict(frappe.local.conf, {"whatsapp_secret": "right"}),
				patch.object(frappe, "get_all", return_value=[event]),
				self.request(headers={"X-Whatsapp-Secret": sent}),
			):
				solve_event.get_events_list()
				data = frappe.response["data"]
				self.assertEqual((data["count"], data["t1"], data["id1"], data["link1"], data["desc1"]), (1, "T", "E1", link, ""))

	def test_old_server_script_addresses_lead_to_the_code(self):
		for old, function in (("get_events_list", solve_event.get_events_list), ("get_ninja_stats", user_api.get_ninja_stats), ("health", common.health)):
			with self.subTest(address=old):
				path = hooks.override_whitelisted_methods[old]
				self.assertIs(frappe.get_attr(path), function)
				self.assertIn(function, frappe.guest_methods)

	def test_health(self):
		common.health()
		self.assertEqual((frappe.response.http_status_code, frappe.response.success), (200, True))

	def test_mentor_link_works_only_while_a_mentor_is_assigned(self):
		request = frappe.new_doc("Mentorship Request")
		request.set_public_view_token()
		self.assertEqual((request.public_view_enabled, request.public_view_token), (0, None))
		request.assigned_mentor = self.me.name
		request.set_public_view_token()
		token = request.public_view_token
		self.assertEqual((request.public_view_enabled, len(token)), (1, 24))
		request.set_public_view_token()
		self.assertEqual(request.public_view_token, token)
		request.assigned_mentor = None
		request.set_public_view_token()
		self.assertEqual(request.public_view_enabled, 0)

	def test_login_links_are_gone(self):
		self.assertFalse(hasattr(auth, "generate_login_url"))

	def test_profile_page_hides_private_fields_from_others(self):
		frappe.set_user(self.me.name)
		text = frappe.as_json(profile.get_user_profile(self.other.username))
		for private in (self.other.name, self.other.mobile_no, "api_key", "last_ip", "birth_date", "wa_id"):
			self.assertNotIn(private, text)
		self.assertIn('"current_user"', text)
		self.assertIn(self.me.name, frappe.as_json(profile.get_user_profile("me")))

	def test_summaries_are_changed_only_by_the_owner(self):
		frappe.set_user(self.me.name)
		with self.assertRaises(frappe.PermissionError):
			user_api.update_user_summary(username=self.other.username)
		with patch.object(frappe, "get_doc") as get_doc:
			try:
				profile.update_user_summary(self.other.username, "x")
			except Exception:
				pass
		get_doc.assert_not_called()

	def test_members_cannot_list_users_after_the_patch(self):
		restrict_personal_data_permissions.execute()
		frappe.set_user(self.me.name)
		self.assertLessEqual(set(frappe.get_list("User", pluck="name")), {self.me.name})
		self.assertTrue(frappe.has_permission("User", "read", self.me.name))
		self.assertFalse(frappe.has_permission("User", "read", self.other.name))
		frappe.set_user(self.service)
		self.assertTrue(frappe.has_permission("User", "read"))
		for doctype, role in (("Ninja Profile", "All"), ("Events Review", "Guest")):
			path = frappe.get_module_path("Solve Ninja", "doctype", frappe.scrub(doctype), frappe.scrub(doctype) + ".json")
			with open(path) as f:
				self.assertNotIn(role, [row["role"] for row in json.load(f)["permissions"]])

	def test_new_accounts_do_not_use_the_phone_as_password(self):
		mobile = "919999900000"
		with patch.object(common, "assign_org", create=True):
			user = common.build_user_doc({"first_name": "Test"}, mobile)
		self.assertGreaterEqual(len(user.new_password), 32)
		self.assertNotIn(mobile, user.new_password)
		registration = frappe.new_doc("Solve Event Registration")
		self.assertNotEqual(registration.build_user_doc({"first_name": "Test"}, mobile).new_password, mobile)


class TestLoginCodes(Group2TestCase):
	def code(self):
		frappe.db.delete("Login OTP", {"user": self.me.name})
		doc = frappe.get_doc(
			{
				"doctype": "Login OTP",
				"mobile": self.me.mobile_no,
				"user": self.me.name,
				"otp": "123456",
				"valid_till": frappe.utils.add_to_date(None, minutes=5),
				"status": "Pending",
			}
		)
		doc.insert(ignore_permissions=True)

	def verify(self, otp):
		return inspect.unwrap(auth.verify_otp_login)(self.me.mobile_no, otp)

	def test_guessing_stops_after_five_tries(self):
		self.code()
		frappe.set_user("Guest")
		manager = MagicMock()
		with patch.object(frappe.local, "login_manager", manager, create=True):
			for _ in range(5):
				self.assertIn("Invalid OTP", self.verify("000000")["message"])
			self.assertFalse(self.verify("123456")["success"])
			manager.post_login.assert_not_called()

	def test_correct_code_logs_in(self):
		self.code()
		frappe.set_user("Guest")
		manager = MagicMock()
		with patch.object(frappe.local, "login_manager", manager, create=True):
			self.assertTrue(self.verify("123456")["success"])
		manager.post_login.assert_called_once()

	def test_only_five_codes_are_sent(self):
		# The counter outlives the rollback: without this, a second run fails and the member gets no codes.
		key = frappe.cache.make_key(f"limit:send_otp_to:{self.other.mobile_no[-10:]}")
		frappe.cache.delete(key)
		self.addCleanup(frappe.cache.delete, key)
		frappe.set_user("Guest")
		with patch.object(auth, "send_hsm_otp", return_value=True) as send:
			results = [auth.send_otp(self.other.mobile_no)["success"] for _ in range(7)]
		self.assertEqual(results, [True] * 5 + [False] * 2)
		self.assertEqual(send.call_count, 5)

	def test_login_forwards_only_to_our_sites(self):
		for link in ("/desk", "https://dev.solveninja.org/x", "https://solveninja.org"):
			self.assertTrue(access.is_trusted_link(link), link)
		for link in ("//evil.com", "/\\evil.com", "https://evil.com/solveninja.org", "https://solveninja.org.evil.com",
			"https://evilsolveninja.org", "https://solveninja.org@evil.com", "javascript:alert(1)//solveninja.org"):  # fmt: skip
			self.assertFalse(access.is_trusted_link(link), link)


class TestOtherPeoplesRecords(Group2TestCase):
	def test_members_cannot_change_somebody_elses_action(self):
		name = self.event(self.other.name)
		frappe.set_user(self.me.name)
		for call, method in ((events.create_events, "PUT"), (events.update_events, "POST")):
			with self.subTest(call=call.__name__), self.request(method, event_id=name, title="Hacked"):
				self.assertEqual(call().status_code, 403)
		self.assertEqual(frappe.db.get_value("Events", name, "title"), "Security test")

	def test_members_cannot_give_away_or_approve_their_action(self):
		name = self.event(self.me.name)
		frappe.set_user(self.me.name)
		data = {"title": "Mine", "user": self.other.name, "verified_by": "x", "skills": {"Leader": "x"}}
		with self.request(event_id=name, **data):
			self.assertLess(events.update_events().status_code, 400)
		row = frappe.db.get_value("Events", name, ["title", "user", "verified_by"], as_dict=True)
		self.assertEqual((row.title, row.user, row.verified_by or None), ("Mine", self.me.name, None))
		self.assertFalse(frappe.db.exists("Energy Point Log", {"reference_name": name, "badge": "Leader"}))

	def test_services_can_still_change_any_action(self):
		name = self.event(self.other.name)
		frappe.set_user(self.service)
		with self.request(event_id=name, title="From CMP"):
			self.assertLess(events.update_events().status_code, 400)
		self.assertEqual(frappe.db.get_value("Events", name, "title"), "From CMP")

	def test_attachments_go_only_to_own_actions(self):
		theirs, mine = self.event(self.other.name), self.event(self.me.name)
		frappe.set_user(self.me.name)
		saved = SimpleNamespace(file_url="/files/test.png", file_name="test.png")
		with patch.object(EventsManager, "_save_uploaded_file", return_value=saved), self.request():
			frappe.request.files = {"file": SimpleNamespace(filename="test.png")}
			EventsManager.upload_attachment({"event_id": theirs})
			EventsManager.upload_attachment({"event_id": mine})
		self.assertFalse(frappe.db.get_value("Events", theirs, "attachment1"))
		self.assertEqual(frappe.db.get_value("Events", mine, "attachment1"), "/files/test.png")

	def test_cover_image_is_changed_only_by_the_creator(self):
		name = frappe.get_all("Solve Event", pluck="name", limit=1)[0]
		frappe.db.set_value("Solve Event", name, "owner", self.other.name)
		frappe.set_user(self.me.name)
		with self.request(), self.assertRaises(frappe.PermissionError):
			solve_event.set_solve_event_cover_image(name, "/files/evil.png")
		frappe.set_user(self.other.name)
		with self.request():
			self.assertTrue(solve_event.set_solve_event_cover_image(name, "/files/new.png")["success"])

	def test_reviews_accept_only_the_form_fields_once(self):
		for doctype, submit, extra in (
			("User Review", user_api.submit_user_review, {"user": self.me.name}),
			("Events Review", events.submit_event_review, {"events": self.event(self.me.name)}),
		):
			doc = frappe.get_doc({"doctype": doctype, "status": "Pending", **extra})
			doc.flags.ignore_permissions = doc.flags.ignore_mandatory = True
			doc.insert()
			field = next(iter(extra))
			frappe.set_user("Guest")
			answer = {"review": doc.name, field: "changed", "owner": "x", "desigantion": "Mayor", "status": "Accepted"}
			with self.subTest(doctype=doctype):
				submit(json.dumps(answer))
				row = frappe.db.get_value(doctype, doc.name, [field, "designation", "status"], as_dict=True)
				self.assertEqual((row[field], row.designation, row.status), (extra[field], "Mayor", "Accepted"))
				with self.assertRaises(frappe.PermissionError):
					submit(json.dumps({**answer, "status": "Rejected"}))
			frappe.set_user(self.original_user)


class TestWhatsapp(Group2TestCase):
	def test_only_whatsapp_can_act_by_phone_number(self):
		calls = {
			"record": lambda: chatbot_single_message_action.record_action(mobile="1"),
			"transcribe": lambda: conversational_record_action.transcribe_audio("x", 1, 1),
			"event": lambda: solve_event.event_checkin("1", "x"),
			"program": lambda: solve_event.program_checkin("1", "x"),
			"register": lambda: solve_event_registration.register_solve_event("x", "1"),
		}
		frappe.set_user("Guest")
		with patch.dict(frappe.local.conf, {"whatsapp_secret": "right"}), patch.object(frappe, "enqueue") as enqueue:
			for headers in ({}, {"X-Whatsapp-Secret": "wrong"}):
				for name, call in calls.items():
					with self.subTest(name=name, headers=headers), self.request(headers=headers):
						with self.assertRaises(frappe.PermissionError):
							inspect.unwrap(call)()
			enqueue.assert_not_called()
			with self.request(headers={"X-Whatsapp-Secret": "right"}):
				self.assertEqual(calls["transcribe"]()["status"], "success")
			frappe.set_user(self.service)
			with self.request():
				self.assertEqual(calls["transcribe"]()["status"], "success")
