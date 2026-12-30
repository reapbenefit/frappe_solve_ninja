# Copyright (c) 2025, ReapBenefit and Contributors
# See license.txt

import json
from unittest.mock import patch

import frappe
import requests
from frappe.tests import IntegrationTestCase

from solve_ninja.solve_ninja.doctype.glific_settings import glific_settings as glific_settings_api
from solve_ninja.solve_ninja.doctype.glific_settings.glific_settings import (
	LOGIN_MFA_CACHE_KEY,
	MFA_REAUTH_MESSAGE,
	OTP_RESEND_CACHE_KEY,
	OTP_VERIFY_LIMIT_NAME,
)


class FakeResponse:
	def __init__(self, status_code, payload=None, text=None):
		self.status_code = status_code
		self._payload = payload
		if text is not None:
			self.text = text
		elif payload is None:
			self.text = ""
		else:
			self.text = json.dumps(payload)

	def json(self):
		if self._payload is None:
			raise ValueError("No JSON body")
		return self._payload

	def raise_for_status(self):
		if self.status_code >= 400:
			raise requests.HTTPError(f"{self.status_code} error")


def token_payload():
	return {
		"data": {
			"access_token": "test-access-token",
			"renewal_token": "test-renewal-token",
			"token_expiry_time": "2026-12-31T12:00:00.000000Z",
			"last_login_time": "2026-12-30T12:00:00Z",
		}
	}


class TestGlificSettings(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.settings = frappe.get_doc("Glific Settings")
		self.saved_tokens = []
		self.session_calls = 0
		self.renew_calls = 0
		self.graphql_calls = 0
		frappe.cache().delete_value(LOGIN_MFA_CACHE_KEY)
		frappe.cache().delete_value(OTP_RESEND_CACHE_KEY)
		frappe.cache().delete_value(frappe.cache().make_key(f"limit:{OTP_VERIFY_LIMIT_NAME}:glific_settings"))
		self.addCleanup(frappe.cache().delete_value, LOGIN_MFA_CACHE_KEY)
		self.addCleanup(frappe.cache().delete_value, OTP_RESEND_CACHE_KEY)

		def fake_save(data):
			self.saved_tokens.append(
				{
					"access_token": data.get("access_token"),
					"renewal_token": data.get("renewal_token"),
					"token_expiry_time": data.get("token_expiry_time"),
				}
			)
			self.settings.access_token = data.get("access_token")
			self.settings.renewal_token = data.get("renewal_token")
			self.settings.token_expiry_time = data.get("token_expiry_time")
			self.settings._clear_login_mfa_required()

		self.save_patch = patch.object(self.settings, "_save_tokens", side_effect=fake_save)
		self.save_patch.start()
		self.addCleanup(self.save_patch.stop)

	def _session_url(self):
		return self.settings._make_api_url("/api/v1/session")

	def _renew_url(self):
		return self.settings._make_api_url("/api/v1/session/renew")

	def _graphql_url(self):
		return self.settings._make_api_url("/api")

	def test_password_login_saves_tokens_when_glific_returns_them(self):
		def fake_post(url, json=None, headers=None, timeout=None):
			self.assertEqual(url, self._session_url())
			self.assertNotIn("otp", (json or {}).get("user") or {})
			self.session_calls += 1
			return FakeResponse(200, token_payload())

		with patch("requests.post", side_effect=fake_post):
			result = self.settings.connect_to_glific()

		self.assertTrue(result.get("success"))
		self.assertEqual(self.session_calls, 1)
		self.assertEqual(len(self.saved_tokens), 1)
		self.assertEqual(self.saved_tokens[0]["access_token"], "test-access-token")

	def test_password_login_mfa_required_does_not_save_tokens(self):
		def fake_post(url, json=None, headers=None, timeout=None):
			self.session_calls += 1
			return FakeResponse(200, {"data": {"mfa_required": True, "sent_to": ["whatsapp", "email"]}})

		with patch("requests.post", side_effect=fake_post):
			result = self.settings.connect_to_glific()

		self.assertFalse(result.get("success"))
		self.assertTrue(result.get("mfa_required"))
		self.assertEqual(result.get("sent_to"), ["whatsapp", "email"])
		self.assertEqual(self.saved_tokens, [])
		self.assertEqual(self.session_calls, 1)

	def test_correct_otp_saves_tokens(self):
		def fake_post(url, json=None, headers=None, timeout=None):
			self.session_calls += 1
			self.assertEqual((json or {}).get("user", {}).get("otp"), "123456")
			return FakeResponse(200, token_payload())

		with patch("requests.post", side_effect=fake_post):
			result = self.settings.verify_glific_otp("123456")

		self.assertTrue(result.get("success"))
		self.assertEqual(len(self.saved_tokens), 1)

	def test_wrong_otp_does_not_save_tokens(self):
		def fake_post(url, json=None, headers=None, timeout=None):
			return FakeResponse(
				400,
				{"error": {"status": 400, "message": "The code is wrong or has expired."}},
			)

		with patch("requests.post", side_effect=fake_post):
			result = self.settings.verify_glific_otp("000000")

		self.assertFalse(result.get("success"))
		self.assertEqual(result.get("msg"), "The code is wrong or has expired.")
		self.assertEqual(self.saved_tokens, [])

	def test_resend_before_30_seconds_is_rejected(self):
		frappe.cache().set_value(OTP_RESEND_CACHE_KEY, 1, expires_in_sec=30)
		with patch("requests.post") as post:
			with self.assertRaises(frappe.ValidationError) as raised:
				self.settings.resend_glific_otp()
		self.assertIn("30 seconds", str(raised.exception))
		post.assert_not_called()

	def test_successful_renew_does_not_start_mfa(self):
		def fake_post(url, json=None, headers=None, timeout=None):
			if url == self._graphql_url():
				self.graphql_calls += 1
				if self.graphql_calls == 1:
					return FakeResponse(401, {"error": {"code": 401, "message": "Not authenticated"}})
				return FakeResponse(200, {"data": {"ok": True}})
			if url == self._renew_url():
				self.renew_calls += 1
				return FakeResponse(200, token_payload())
			if url == self._session_url():
				self.session_calls += 1
				return FakeResponse(200, {"data": {"mfa_required": True, "sent_to": ["whatsapp"]}})
			self.fail(f"Unexpected URL {url}")

		with patch("requests.post", side_effect=fake_post):
			result = self.settings._api_graphql_post_with_reauth({"query": "{ currentUser { id } }"})

		self.assertEqual(result, {"data": {"ok": True}})
		self.assertEqual(self.renew_calls, 1)
		self.assertEqual(self.session_calls, 0)
		self.assertEqual(self.graphql_calls, 2)

	def test_failed_renew_and_mfa_required_does_not_retry_password_login(self):
		def fake_post(url, json=None, headers=None, timeout=None):
			if url == self._graphql_url():
				self.graphql_calls += 1
				return FakeResponse(401, {"error": {"code": 401, "message": "Not authenticated"}})
			if url == self._renew_url():
				self.renew_calls += 1
				return FakeResponse(401, {"error": {"status": 401, "message": "Invalid token"}})
			if url == self._session_url():
				self.session_calls += 1
				return FakeResponse(200, {"data": {"mfa_required": True, "sent_to": ["whatsapp"]}})
			self.fail(f"Unexpected URL {url}")

		with patch("requests.post", side_effect=fake_post):
			with self.assertRaises(frappe.ValidationError) as first:
				self.settings._api_graphql_post_with_reauth({"query": "{ currentUser { id } }"})
			self.assertIn(MFA_REAUTH_MESSAGE, str(first.exception))
			with self.assertRaises(frappe.ValidationError) as second:
				self.settings._api_graphql_post_with_reauth({"query": "{ currentUser { id } }"})
			self.assertIn(MFA_REAUTH_MESSAGE, str(second.exception))

		self.assertEqual(self.session_calls, 1)
		self.assertEqual(self.saved_tokens, [])

	def test_failed_renew_saves_tokens_when_glific_returns_them_immediately(self):
		def fake_post(url, json=None, headers=None, timeout=None):
			if url == self._graphql_url():
				self.graphql_calls += 1
				if self.graphql_calls == 1:
					return FakeResponse(401, {"error": {"code": 401, "message": "Not authenticated"}})
				return FakeResponse(200, {"data": {"ok": True}})
			if url == self._renew_url():
				self.renew_calls += 1
				return FakeResponse(401, {"error": {"status": 401, "message": "Invalid token"}})
			if url == self._session_url():
				self.session_calls += 1
				return FakeResponse(200, token_payload())
			self.fail(f"Unexpected URL {url}")

		with patch("requests.post", side_effect=fake_post):
			result = self.settings._api_graphql_post_with_reauth({"query": "{ currentUser { id } }"})

		self.assertEqual(result, {"data": {"ok": True}})
		self.assertEqual(self.session_calls, 1)
		self.assertEqual(len(self.saved_tokens), 1)

	def test_guest_and_member_cannot_call_otp_methods(self):
		original = frappe.session.user
		self.addCleanup(frappe.set_user, original)
		admins = frappe.get_all(
			"Has Role", {"role": "System Manager", "parenttype": "User"}, pluck="parent"
		)
		member = frappe.get_all(
			"User",
			{"enabled": 1, "name": ["not in", [*admins, "Administrator", "Guest"]]},
			pluck="name",
			limit=1,
		)[0]
		for user in ("Guest", member):
			frappe.set_user(user)
			for call in (
				glific_settings_api.connect_to_glific,
				lambda: glific_settings_api.verify_glific_otp("123456"),
				glific_settings_api.resend_glific_otp,
			):
				with self.subTest(user=user, call=getattr(call, "__name__", "verify")):
					with self.assertRaises(frappe.PermissionError):
						call()
