# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Attacks that must keep failing. Nothing here saves to the database or calls an outside service."""

import inspect
import io
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
from frappe.utils import file_manager

from solve_ninja.api import audio_transcribe, auth, common, conversational_record_action
from solve_ninja.api import user as user_api
from solve_ninja.overrides import handle
from solve_ninja.safe_files import MEDIA, recording_path, safe_filename
from solve_ninja.services.events_manager import EventsManager
from solve_ninja.services.speech_manager import SpeechManager

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
JPG = b"\xff\xd8\xff\xe0" + b"0" * 32
WEBM = b"\x1a\x45\xdf\xa3" + b"0" * 32
OGG = b"OggS" + b"0" * 32
ATTACK_NAMES = (
	"../../../../evil.png",
	"..\\..\\evil.png",
	"/etc/cron.d/evil.png",
	"a/../../evil.png",
	"evil.png\x00.py",
	"..",
	"",
)


def upload(name, content):
	return SimpleNamespace(filename=name, stream=io.BytesIO(content), read=io.BytesIO(content).read)


class SecurityTestCase(unittest.TestCase):
	def setUp(self):
		self.original_user = frappe.session.user
		commit = patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)
		self.addCleanup(self._restore)

	def _restore(self):
		frappe.set_user(self.original_user)
		frappe.local.message_log = []

	def member(self, admin=False):
		admins = frappe.get_all(
			"Has Role", {"role": "System Manager", "parenttype": "User"}, pluck="parent"
		)
		return frappe.db.get_value(
			"User",
			{
				"enabled": 1,
				"mobile_no": ["is", "set"],
				"name": ["in" if admin else "not in", [n for n in admins if n != "Administrator"]],
			},
			["name", "mobile_no"],
			as_dict=True,
		)

	def request(self, **data):
		request = SimpleNamespace(
			data=json.dumps(data).encode(), method="POST", files={}, headers={}, args={}, form={}
		)
		return patch.object(frappe.local, "request", request, create=True)


class TestUploads(SecurityTestCase):
	def test_name_never_contains_a_path(self):
		for name in ATTACK_NAMES:
			with self.subTest(name=name):
				self.assertRegex(safe_filename(name, PNG, MEDIA), r"\A[A-Za-z0-9-]+\.png\Z")

	def test_original_attack_stays_in_the_files_folder(self):
		with tempfile.TemporaryDirectory() as root:
			files = os.path.join(root, "site", "public", "files")
			os.makedirs(files)
			with patch.object(
				file_manager, "get_files_path", side_effect=lambda *p, **k: os.path.join(files, *p)
			):
				file_manager.save_file_on_filesystem(safe_filename("../../../evil.png", PNG, MEDIA), PNG)
			written = [os.path.join(d, f) for d, _, names in os.walk(root) for f in names]
			self.assertEqual(len(written), 1)
			self.assertEqual(os.path.dirname(written[0]), files)

	def test_dangerous_content_is_refused(self):
		for name, content in (
			("a.png", b"<html><script>alert(1)</script></html>"),
			("a.svg", b"<svg onload=alert(1)>"),
			("a.py", b"import os"),
			("a.html", b"<!doctype html>"),
			("a.png", b""),
		):
			with self.subTest(name=name), self.assertRaises(frappe.ValidationError):
				safe_filename(name, content, MEDIA)

	def test_extension_comes_from_the_content(self):
		self.assertTrue(safe_filename("page.html", PNG, MEDIA).endswith(".png"))
		self.assertTrue(safe_filename("photo.jpeg", JPG, MEDIA).endswith(".jpeg"))
		self.assertTrue(safe_filename("note.oga", OGG, MEDIA).endswith(".oga"))

	def test_every_upload_route_uses_a_safe_name(self):
		response = MagicMock(content=PNG, headers={})
		with patch("solve_ninja.services.events_manager.save_file") as save:
			EventsManager._save_uploaded_file(upload("../../evil.png", PNG), None)
			with patch("solve_ninja.services.events_manager.fetch_public_url", return_value=response):
				EventsManager._save_file_from_url("https://example.com/x/evil.html", None)
		names = [call.kwargs["fname"] for call in save.call_args_list]

		with self.request(), patch.object(handle, "save_file") as save:
			frappe.request.files = {"file": upload("../../evil.png", PNG)}
			handle.upload_file()
		names.append(save.call_args.args[0])

		response = MagicMock(content=OGG, headers={})
		with (
			patch.object(audio_transcribe, "save_file") as save,
			patch.object(audio_transcribe, "fetch_public_url", return_value=response),
		):
			audio_transcribe.save_audio_from_url("https://example.com/voice.oga")
		names.append(save.call_args.kwargs["fname"])

		self.assertEqual(len(names), 4)
		for name in names:
			self.assertRegex(name, r"\A[A-Za-z0-9-]+\.(png|oga)\Z")


class TestRecordings(SecurityTestCase):
	def test_only_recordings_can_be_opened(self):
		with tempfile.TemporaryDirectory() as root:
			for folder in ("private", "public"):
				os.makedirs(os.path.join(root, folder, "files"))
			for path in ("site_config.json", "private/files/a.webm", "private/files/list.csv", "secret.wav"):
				with open(os.path.join(root, path), "wb") as f:
					f.write(WEBM)
			os.symlink(os.path.join(root, "secret.wav"), os.path.join(root, "private/files/link.wav"))

			with patch.object(frappe, "get_site_path", side_effect=lambda *p: os.path.join(root, *p)):
				self.assertTrue(recording_path("/private/files/a.webm", True).endswith("a.webm"))
				for bad in (
					"site_config.json",
					"/site_config.json",
					"/private/files/../../site_config.json",
					"/private/files/../../secret.wav",
					"/private/files//etc/passwd",
					"/private/files/list.csv",
					"/private/files/link.wav",
					"/private/files/",
					"",
					None,
				):
					with self.subTest(path=bad), self.assertRaises(frappe.ValidationError):
						recording_path(bad, True)

	def test_nothing_is_sent_for_a_refused_path(self):
		with (
			patch("solve_ninja.services.speech_manager.SarvamAI") as speech,
			patch.object(audio_transcribe, "SarvamAI") as other,
			patch.object(frappe, "log_error"),
		):
			result = SpeechManager.voice_to_text("site_config.json")
			self.assertEqual(
				audio_transcribe.transcribe_sarvam("/files/../../site_config.json"), {"error": "File not found"}
			)
		speech.return_value.speech_to_text.transcribe.assert_not_called()
		other.assert_not_called()
		self.assertIsNone(result.error_data)

	def test_job_that_runs_a_named_function_is_internal(self):
		self.assertNotIn(audio_transcribe.upload_and_create_sarvam_job, frappe.whitelisted)
		with patch.object(frappe, "enqueue") as enqueue:
			conversational_record_action.transcribe_audio("https://example.com/a.oga", "1", "2")
		self.assertTrue(enqueue.call_args.args[0].endswith("upload_and_create_sarvam_job"))

	def test_job_id_cannot_be_a_path(self):
		with patch.object(audio_transcribe, "SarvamAI") as client:
			for bad in ("../../x", "a/b", "", None):
				with self.subTest(job=bad), self.assertRaises(frappe.ValidationError):
					audio_transcribe.get_sarvam_job_status(bad)
		client.assert_not_called()


class TestAccounts(SecurityTestCase):
	def test_member_and_guest_are_refused(self):
		for name in (self.member().name, "Guest"):
			frappe.set_user(name)
			for function in (user_api.new, auth.generate_login_url, common.reset_password):
				function = inspect.unwrap(function)  # skip the rate limiter
				with self.subTest(user=name == "Guest", function=function.__name__):
					with self.request(mobile="9999999999", mobile_no="9999999999", email="x@example.com"):
						with self.assertRaises(frappe.PermissionError):
							function()

	def test_new_user_ignores_access_fields(self):
		frappe.set_user("Administrator")
		document = MagicMock()
		with (
			self.request(
				mobile_no="0000000001",
				email="security-test@example.com",
				first_name="Test",
				roles=[{"role": "System Manager"}],
				role_profile_name="Admin",
				user_type="System User",
				new_password="x",
				api_key="x",
			),
			patch.object(frappe, "get_doc", return_value=document) as get_doc,
		):
			user_api.new()
		self.assertEqual(set(get_doc.call_args.args[0]), {"doctype", "mobile_no", "email", "first_name"})
		document.insert.assert_called_once()

	def test_admin_accounts_cannot_be_taken_over(self):
		admin = self.member(admin=True)
		frappe.set_user("Administrator")
		login = inspect.unwrap(auth.generate_login_url)
		manager = MagicMock()
		with patch.object(frappe.local, "login_manager", manager, create=True):
			with self.request(mobile=admin.mobile_no), patch.object(
				auth, "parse_request_data", return_value={"mobile": admin.mobile_no}
			), patch.object(auth, "find_user_by_mobile", return_value=(admin.name, admin.mobile_no, "x")):
				login()
		manager.login_as.assert_not_called()

		with self.request(mobile=admin.mobile_no, password="x"), patch(
			"frappe.core.doctype.user.user.User.save"
		) as save:
			common.reset_password()
		save.assert_not_called()

	def test_admin_can_still_reset_a_member_password(self):
		member = self.member()
		frappe.set_user("Administrator")
		with self.request(mobile=member.mobile_no, password="x"), patch(
			"frappe.core.doctype.user.user.User.save"
		) as save:
			common.reset_password()
		save.assert_called_once()

	def test_logout_only_ends_your_own_sessions(self):
		member, other = self.member().name, self.member(admin=True).name
		with patch.object(user_api, "frappe_logout"), patch.object(user_api, "clear_sessions") as clear:
			for name in (member, "Guest"):
				frappe.set_user(name)
				with self.assertRaises(frappe.PermissionError):
					user_api.logout(username=other)
			clear.assert_not_called()

			frappe.set_user(member)
			user_api.logout()
			clear.assert_called_once_with(user=member, force=True)


class TestSearch(SecurityTestCase):
	def search(self, organization):
		return common.search_users_(filters=json.dumps({"organization": organization}))

	def test_filter_cannot_change_the_query(self):
		for attack in ("x' OR '1'='1", "x'; SELECT 1; --", "x' UNION SELECT name FROM \"tabUser\" --", "%(x)s", "'"):
			with self.subTest(attack=attack):
				self.assertEqual(self.search(attack), [])

	def test_real_organization_still_works(self):
		rows = frappe.db.sql(
			"""select u.org_id, count(distinct u.name) from "tabUser" u join "tabEvents" e on e."user" = u.name
			where u.enabled = 1 and coalesce(u.org_id, '') <> '' group by 1 order by 2 desc limit 1"""
		)
		if not rows:
			self.skipTest("No organization with actions on this site")
		self.assertEqual(len(self.search(rows[0][0])), min(rows[0][1], 100))
		self.assertEqual(len(common.search_users_(page_length=3)), 3)
