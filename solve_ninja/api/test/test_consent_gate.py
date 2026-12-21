# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import sys
import types
from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.exceptions import PermissionError
from frappe.tests import IntegrationTestCase

from solve_ninja.api import consent_gate


@contextmanager
def mock_consent_status_api(return_value):
	"""Mock solve_ninja.api.consent.get_user_consent_status even if Track A module is absent."""
	try:
		import solve_ninja.api.consent as consent_mod  # noqa: F401

		with patch(
			"solve_ninja.api.consent.get_user_consent_status",
			return_value=return_value,
		) as mocked:
			yield mocked
	except ImportError:
		stub_mod = types.ModuleType("solve_ninja.api.consent")
		calls = []

		def fake_status(*args, **kwargs):
			calls.append((args, kwargs))
			return return_value

		stub_mod.get_user_consent_status = fake_status
		with patch.dict(sys.modules, {"solve_ninja.api.consent": stub_mod}):
			yield calls


class TestConsentGate(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.original_flag = frappe.db.get_single_value(
			"Solve Ninja Settings", "require_consent_before_actions"
		)

	def tearDown(self):
		frappe.db.set_single_value(
			"Solve Ninja Settings",
			"require_consent_before_actions",
			self.original_flag or 0,
		)
		frappe.clear_cache(doctype="Solve Ninja Settings")
		frappe.set_user("Administrator")

	def _set_enforcement_flag(self, enabled: int):
		frappe.db.set_single_value(
			"Solve Ninja Settings",
			"require_consent_before_actions",
			enabled,
		)
		frappe.clear_cache(doctype="Solve Ninja Settings")

	def test_flag_off_allows_without_blocking(self):
		self._set_enforcement_flag(0)
		self.assertFalse(consent_gate.is_consent_enforcement_enabled())

		result = consent_gate.check_user_consent_gate()
		self.assertEqual(
			result,
			{
				"enforcement_enabled": False,
				"requires_consent": False,
				"is_consent_complete": True,
			},
		)
		self.assertTrue(consent_gate.assert_consent_complete())

	def test_enforcement_status_follows_flag_for_guest(self):
		frappe.set_user("Guest")
		self._set_enforcement_flag(0)
		self.assertEqual(consent_gate.get_consent_enforcement_status(), {"enforcement_enabled": False})
		self._set_enforcement_flag(1)
		self.assertEqual(consent_gate.get_consent_enforcement_status(), {"enforcement_enabled": True})

	def test_flag_on_incomplete_consent_requires_consent_and_blocks(self):
		self._set_enforcement_flag(1)
		self.assertTrue(consent_gate.is_consent_enforcement_enabled())

		incomplete_status = {
			"is_consent_complete": False,
			"age_band": "under_18",
			"missing_consent_types": ["guardian", "student_self"],
			"accepted_documents": [],
		}

		with (
			patch.object(frappe.db, "exists", return_value=True),
			mock_consent_status_api(incomplete_status),
		):
			gate = consent_gate.check_user_consent_gate(user="Administrator")
			self.assertTrue(gate["enforcement_enabled"])
			self.assertTrue(gate["requires_consent"])
			self.assertFalse(gate["is_consent_complete"])
			self.assertEqual(gate["missing_consent_types"], ["guardian", "student_self"])

			with self.assertRaises(PermissionError):
				consent_gate.assert_consent_complete(user="Administrator")

	def test_flag_on_complete_consent_allows(self):
		self._set_enforcement_flag(1)

		complete_status = {
			"is_consent_complete": True,
			"age_band": "18_plus",
			"missing_consent_types": [],
			"accepted_documents": [{"consent_type": "adult_self", "document_version": "v1"}],
		}

		with (
			patch.object(frappe.db, "exists", return_value=True),
			mock_consent_status_api(complete_status),
		):
			gate = consent_gate.check_user_consent_gate(user="Administrator")
			self.assertTrue(gate["enforcement_enabled"])
			self.assertFalse(gate["requires_consent"])
			self.assertTrue(gate["is_consent_complete"])
			self.assertEqual(gate["age_band"], "18_plus")
			self.assertTrue(consent_gate.assert_consent_complete(user="Administrator"))

	def test_flag_on_unmigrated_doctype_fails_safely(self):
		self._set_enforcement_flag(1)

		with patch.object(frappe.db, "exists", return_value=False):
			gate = consent_gate.check_user_consent_gate(user="Administrator")
			self.assertTrue(gate["enforcement_enabled"])
			self.assertFalse(gate["requires_consent"])
			self.assertTrue(gate["is_consent_complete"])
			self.assertTrue(consent_gate.assert_consent_complete(user="Administrator"))
