# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Smaller holes: event approval, internal addresses, paid functions, keys. Everything is rolled back."""

import importlib
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

import frappe

from solve_ninja import safe_fetch
from solve_ninja.api import audio_transcribe, bhashini, campaign, common, events_metadata
from solve_ninja.api import solve_event_participation, text_to_speech, voice_to_text
from solve_ninja.api import user as user_api
from solve_ninja.api.test.test_security_group2 import Group2TestCase
from solve_ninja.api.v1 import chat, initiative_request, mentorship_request, solve_event
from solve_ninja.patches import remove_guest_read_permissions, remove_role_field_from_public_user_forms
from solve_ninja.services.events_manager import EventsManager
from solve_ninja.services.mentorship_request_manager import MentorshipRequestManager
from solve_ninja.solve_ninja.doctype.glific_settings import glific_settings
from solve_ninja.utils import find_or_create_user_by_mobile


def load_certificate():
	"""The old PDF libraries are missing on some servers."""
	names = ("PyPDF2", "pdfkit", "distutils", "distutils.version", "frappe.utils.pdf")
	with patch.dict(sys.modules, {name: MagicMock() for name in names}):
		return importlib.import_module("solve_ninja.api.certificate")


class TestEventApproval(Group2TestCase):
	def create(self, user):
		frappe.set_user(user)
		doc = MagicMock()
		doc.name, doc.title = "x", "x"
		data = {
			"title": "Security test",
			"type": "Workshop",
			"description": "x",
			"start": "2030-01-01 10:00:00",
			"end": "2030-01-01 11:00:00",
			"city": "x",
			"people_expected": 5,
			"approval_status": "Approved",
		}
		with self.request(**data), patch.object(solve_event.frappe, "get_doc", return_value=doc) as get_doc:
			solve_event.create_solve_event()
		return get_doc.call_args.args[0]["approval_status"]

	def test_members_cannot_approve_their_own_event(self):
		self.assertEqual(self.create(self.me.name), "Pending Review")

	def test_staff_can_approve(self):
		self.assertEqual(self.create(self.service), "Approved")


class TestInternalAddresses(Group2TestCase):
	def setUp(self):
		super().setUp()
		self.hits = hits = []

		class Handler(BaseHTTPRequestHandler):
			def do_GET(self):
				hits.append(self.path)
				if self.path == "/redirect":
					self.send_response(302)
					self.send_header("Location", "/secret")
				else:
					self.send_response(200)
				self.end_headers()
				if self.path != "/redirect":
					self.wfile.write(b"x" * 200)

			def log_message(self, *args):
				pass

		self.server = HTTPServer(("127.0.0.1", 0), Handler)
		threading.Thread(target=self.server.serve_forever, daemon=True).start()
		self.addCleanup(self.server.server_close)
		self.addCleanup(self.server.shutdown)
		self.port = self.server.server_port

	def test_private_addresses_are_recognised(self):
		for ip in ("127.0.0.1", "10.0.0.5", "172.31.3.18", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0",
			"::1", "fe80::1%eth0", "fd00:ec2::254", "::ffff:169.254.169.254", "224.0.0.1"):  # fmt: skip
			self.assertFalse(safe_fetch.is_public_address(ip), ip)
		for ip in ("13.200.159.26", "8.8.8.8", "2606:4700::1111"):
			self.assertTrue(safe_fetch.is_public_address(ip), ip)

	def test_every_download_refuses_internal_addresses(self):
		for host in ("127.0.0.1", "localhost"):
			url = f"http://{host}:{self.port}/secret.png"
			calls = {
				"photo": lambda url=url: EventsManager._save_file_from_url(url, None),
				"audio": lambda url=url: audio_transcribe.save_audio_from_url(url),
			}
			for name, call in calls.items():
				with self.subTest(name=name, host=host), patch.object(frappe, "get_doc"):
					with self.assertRaises(Exception):
						call()
			frappe.set_user(self.service)
			for module in (voice_to_text, bhashini):
				with self.subTest(module=module.__name__, host=host):
					with self.request(service_id="x", src_lang_code="en", audio_url=url):
						try:
							module.transcribe_audio()
						except Exception:
							pass
		self.assertEqual(self.hits, [])

	def test_redirects_are_checked_again(self):
		with patch.object(safe_fetch, "is_public_address", side_effect=[True, False]):
			# The server closes the connection after each reply, so the redirect connects again.
			with self.assertRaises(safe_fetch.requests.RequestException):
				safe_fetch.fetch_public_url(f"http://127.0.0.1:{self.port}/redirect")
		self.assertEqual(self.hits, ["/redirect"])

	def test_public_files_still_download_within_the_size_limit(self):
		url = f"http://127.0.0.1:{self.port}/photo.png"
		with patch.object(safe_fetch, "is_public_address", return_value=True):
			self.assertEqual(safe_fetch.fetch_public_url(url).content, b"x" * 200)
			with patch.object(safe_fetch, "MAX_BYTES", 100), self.assertRaises(safe_fetch.BlockedAddress):
				safe_fetch.fetch_public_url(url)


class TestPaidFunctions(Group2TestCase):
	def test_unused_paid_functions_are_closed(self):
		certificate = load_certificate()
		calls = (
			text_to_speech.text_to_speech,
			voice_to_text.transcribe_audio,
			bhashini.transcribe_audio,
			bhashini.transcribe,
			bhashini.translation,
			audio_transcribe.transcribe_sarvam,
			audio_transcribe.upload_and_transcribe_sarvam,
			lambda: audio_transcribe.get_sarvam_job_status("x"),
			lambda: certificate.get_certificate(self.other.mobile_no, "x"),
			lambda: common.download_profile(self.other.name),
			glific_settings.connect_to_glific,
			lambda: glific_settings.verify_glific_otp("123456"),
			glific_settings.resend_glific_otp,
		)
		with patch.dict(frappe.local.conf, {"whatsapp_secret": None}):
			for user in ("Guest", self.me.name):
				frappe.set_user(user)
				for index, call in enumerate(calls):
					with self.subTest(user=user, index=index), self.request():
						with self.assertRaises(frappe.PermissionError):
							call()

	def test_repeated_calls_are_stopped(self):
		calls = {
			"start_chat": (chat.initiate_chat, 200),
			"chat_message": (chat.continue_chat, 1500),
			"add_contact_to_glific": (user_api.add_contact_to_glific, 500),
			"add_user": (common.add_user, 500),
			"fetch_full_profile_visitor": (common.fetch_full_profile, 60),
			"campaign_petition": (lambda: campaign.submit_campaign_petition({}), 100),
			"action_view": (lambda: events_metadata.record_action_view("x"), 1000),
			"initiative_request": (initiative_request.submit_initiative_request, 100),
			"voice_to_text": (lambda: audio_transcribe.voice_to_text("/private/files/x.wav"), 300),
		}
		frappe.set_user("Guest")
		for name, (call, limit) in calls.items():
			key = frappe.cache.make_key(f"limit:{name}:unknown")
			with self.subTest(name=name), patch.object(frappe.local, "request_ip", None, create=True):
				frappe.cache.set(key, limit, ex=60)
				self.addCleanup(frappe.cache.delete, key)
				with self.request(), self.assertRaises(frappe.TooManyRequestsError):
					call()

	def test_sign_up_cannot_be_used_to_look_up_many_numbers(self):
		key = frappe.cache.make_key("limit:add_user_existing:unknown")
		frappe.cache.set(key, 60, ex=60)
		self.addCleanup(frappe.cache.delete, key)
		frappe.set_user("Guest")
		with patch.object(frappe.local, "request_ip", None, create=True), self.request():
			frappe.local.form_dict = frappe._dict(mobile=self.other.mobile_no, first_name="Test")
			reply = common.add_user().get_data(as_text=True)
		self.assertIn("Too many attempts", reply)
		self.assertNotIn("already exists", reply)

	def test_long_messages_are_refused_and_normal_ones_answered(self):
		frappe.set_user("Guest")
		reply = MagicMock(return_value={"session_id": "x"})

		async def answer(data):
			return reply(data)

		with patch.object(chat.ChatManager, "initiate_chat", side_effect=answer):
			with self.request(user_message="x" * 5001, use_case="x"), self.assertRaises(frappe.ValidationError):
				chat.initiate_chat()
			reply.assert_not_called()
			with self.request(user_message="Hello", use_case="x"):
				self.assertEqual(chat.initiate_chat()["session_id"], "x")


class TestVisitorAccess(Group2TestCase):
	def test_mentorship_requests_need_a_real_mobile_number(self):
		frappe.set_user("Guest")
		for phone in ("%", "_", "@@@", "12345", "9" * 13, "98765abcde", "x@y.org", "९८७६५४३२१०"):
			with self.subTest(phone=phone), patch.object(frappe, "enqueue") as enqueue:
				with patch.object(frappe.local, "request_ip", None, create=True):
					with self.request(mentee_name="Test", phone=phone):
						reply = mentorship_request.create()
				self.assertEqual(reply.status_code, 400)
				enqueue.assert_not_called()
				self.assertIsNone(find_or_create_user_by_mobile(phone))

	def test_mentorship_requests_accept_normal_numbers(self):
		frappe.set_user("Guest")
		result = MentorshipRequestManager.create({"mentee_name": "Test", "phone": f"+91 {self.other.mobile_no[-10:]}"})
		self.assertFalse(result.is_bad_request or result.is_internal_server_error, result.error_data)
		mentee = frappe.db.get_value("Mentorship Request", result.data["id"], "mentee_user")
		self.assertEqual(mentee, self.other.name)

	def test_event_participation_needs_a_login(self):
		self.assertNotIn(solve_event_participation.participate_solve_event, frappe.guest_methods)

	def test_visitors_cannot_read_records_directly(self):
		remove_guest_read_permissions.execute()
		for doctype in remove_guest_read_permissions.DOCTYPES:
			with self.subTest(doctype=doctype):
				folder = Path(frappe.get_app_path("solve_ninja", "solve_ninja", "doctype", frappe.scrub(doctype)))
				definition = frappe.parse_json((folder / f"{frappe.scrub(doctype)}.json").read_text())
				self.assertNotIn("Guest", [row["role"] for row in definition["permissions"]])
				self.assertFalse(frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": "Guest"}))

	def test_visitors_still_see_rooms(self):
		frappe.set_user("Guest")
		self.assertEqual(solve_event.get_adda_rooms()["status"], "success")


class TestSettings(Group2TestCase):
	def test_no_keys_in_the_code(self):
		root = Path(frappe.get_app_path("solve_ninja"))
		for name in ("bhashini", "common", "text_to_speech", "voice_to_text"):
			text = (root / "api" / f"{name}.py").read_text()
			self.assertIsNone(re.search(r"""["'][A-Za-z0-9_-]{45,}["']""", text), name)

	def test_public_form_has_no_role_field(self):
		form = frappe.get_all("Web Form", {"doc_type": "User"}, pluck="name")
		remove_role_field_from_public_user_forms.execute()
		fields = frappe.get_all("Web Form Field", {"parent": ["in", form]}, pluck="fieldname")
		self.assertNotIn("role_profile_name", fields)
		self.assertIn("mobile_no", fields)
