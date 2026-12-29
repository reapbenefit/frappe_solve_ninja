# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Public profiles never show an email, phone number or AI chat. Everything is rolled back."""

import json
from unittest.mock import patch

import frappe

from solve_ninja.api.test.test_security_group2 import Group2TestCase
from solve_ninja.api.v1 import portfolio

REPLY = {
	"username": "x",
	"first_name": "Test",
	"email": "919999999999@solveninja.org",
	"actions": [{"uuid": "a", "title": "Lake", "chat_history": [{"content": "secret chat"}], "skills": [{"label": "S"}]}],
	"expert_reviews": [{"comment": "Good", "reviewer_name": "R"}],
}


class TestPortfolio(Group2TestCase):
	def setUp(self):
		super().setUp()
		self.user, self.username = self.me, self.me.username
		frappe.cache.delete_value(f"cmp_portfolio:{self.username}")
		self.addCleanup(frappe.cache.delete_value, f"cmp_portfolio:{self.username}")
		setting = patch.object(portfolio, "_setting", return_value=False)  # CMP builds the profile
		setting.start()
		self.addCleanup(setting.stop)

	def get(self, user="Guest", username=None):
		frappe.set_user(user)
		with patch.object(portfolio, "_cmp", return_value=json.loads(json.dumps(REPLY))) as cmp:
			return portfolio.get_portfolio(username or self.username), cmp

	def test_private_data_is_removed_for_everyone(self):
		for user in ("Guest", self.user.name):
			text = json.dumps(self.get(user)[0])
			for private in ("@solveninja.org", "9999999999", "secret chat", "chat_history", "email"):
				self.assertNotIn(private, text)
			for public in ("Lake", "Test", "Good"):
				self.assertIn(public, text)

	def test_repeat_visits_use_the_cache_but_owners_see_changes(self):
		self.get()[1].assert_called_once()
		self.get()[1].assert_not_called()
		self.get(self.user.name)[1].assert_called_once()

	def test_only_real_usernames_reach_cmp(self):
		for name in ("../users/x", "no-such-user-here", "", "administrator"):
			frappe.set_user("Guest")
			with patch.object(portfolio, "_cmp") as cmp, self.assertRaises(frappe.DoesNotExistError):
				portfolio.get_portfolio(name)
			cmp.assert_not_called()
