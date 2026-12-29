# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Login codes for people Glific knows but has not opted in. Glific is never contacted; all rolled back."""

from unittest.mock import patch

import frappe

from solve_ninja.api import auth
from solve_ninja.api.test.test_security_group2 import Group2TestCase
from solve_ninja.solve_ninja.doctype.glific_settings.glific_settings import GlificSettings

SENT = {"data": {"sendHsmMessage": {"message": {"id": "1"}, "errors": None}}}
REFUSED = {"errors": [{"message": "Cannot send hsm message to contact, not opted in."}]}
REFUSED_STATUS = {"errors": [{"message": "Cannot send hsm message to contact, invalid BSP status."}]}
REFUSED_INSIDE = {
	"data": {"sendHsmMessage": {"message": None, "errors": [{"key": "x", "message": "Not opted in"}]}}
}
OPTED_IN = {"data": {"optinContact": {"contact": {"id": "77"}, "errors": None}}}


def contact(**values):
	return {"data": {"contactByPhone": {"contact": {"id": "77", "name": "Test", "optoutTime": None, **values}}}}


class TestLoginCodeOptIn(Group2TestCase):
	def setUp(self):
		super().setUp()
		self.send = self.mock(GlificSettings, "send_hsm_message")
		self.lookup = self.mock(GlificSettings, "get_contact_by_phone", return_value=contact())
		self.optin = self.mock(GlificSettings, "optin_contact", return_value=OPTED_IN)
		# Anything not faked above must fail instead of reaching Glific
		self.network = self.mock(GlificSettings, "_post", side_effect=AssertionError("Glific was contacted"))
		self.mock(auth, "limit_calls")
		self.mock(frappe, "log_error")
		frappe.db.set_value("Ninja Profile", self.me.name, "wa_id", "77", update_modified=False)
		frappe.set_user("Guest")

	def mock(self, target, name, **kwargs):
		patcher = patch.object(target, name, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def ask(self):
		result = auth.send_otp(self.me.mobile_no)
		self.network.assert_not_called()
		return result

	def test_opted_in_people_are_left_alone(self):
		self.send.return_value = SENT
		self.assertTrue(self.ask()["success"])
		self.assertEqual(self.send.call_count, 1)
		self.optin.assert_not_called()

	def test_not_opted_in_is_opted_in_and_gets_the_same_code(self):
		for refusal in (REFUSED, REFUSED_STATUS, REFUSED_INSIDE):
			with self.subTest(refusal=refusal):
				self.send.reset_mock()
				self.optin.reset_mock()
				self.send.side_effect = [refusal, SENT]
				self.assertTrue(self.ask()["success"])
				self.optin.assert_called_once()
				self.assertEqual(len(self.optin.call_args.args[0]), 12)
				first, second = self.send.call_args_list
				self.assertEqual(first.args[2], second.args[2])

	def test_opted_out_people_are_not_opted_in(self):
		self.lookup.return_value = contact(optoutTime="2026-01-01T00:00:00Z")
		for refusal in (REFUSED, REFUSED_STATUS):
			with self.subTest(refusal=refusal):
				self.send.reset_mock()
				self.send.return_value = refusal
				result = self.ask()
				self.assertFalse(result["success"])
				self.assertIn("turned off WhatsApp messages", result["message"])
				self.optin.assert_not_called()
				self.assertEqual(self.send.call_count, 1)

	def test_failed_opt_in_does_not_send_again(self):
		self.send.return_value = REFUSED
		failures = (
			{"data": {"optinContact": {"contact": None, "errors": [{"key": "x", "message": "no"}]}}},
			{"errors": [{"message": "no"}]},
			{},
		)
		for failure in failures:
			with self.subTest(failure=failure):
				self.send.reset_mock()
				self.optin.return_value = failure
				self.assertFalse(self.ask()["success"])
				self.assertEqual(self.send.call_count, 1)

	def test_sends_again_only_once(self):
		self.send.return_value = REFUSED
		self.assertFalse(self.ask()["success"])
		self.assertEqual(self.send.call_count, 2)
		self.optin.assert_called_once()

	def test_unknown_contact_is_not_opted_in(self):
		self.send.return_value = REFUSED
		self.lookup.return_value = {"data": {"contactByPhone": {"contact": None}}}
		self.assertFalse(self.ask()["success"])
		self.optin.assert_not_called()

	def test_other_errors_do_not_opt_in(self):
		self.send.return_value = {"errors": [{"message": "Something else"}]}
		self.assertFalse(self.ask()["success"])
		self.optin.assert_not_called()
