# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import hashlib
import random
import uuid
from unittest.mock import patch

import frappe
from frappe.exceptions import PermissionError, ValidationError
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from solve_ninja.api.consent import (
	SERVICE_NAME,
	capture_user_consent,
	get_user_consent_status,
)


class ConsentTestFactory:
	"""Create and clean up isolated users, consent docs, and logs for consent tests."""

	def __init__(self):
		self.users = []
		self.consent_docs = []
		self.user_consents = []
		self.integration_requests = []

	def create_user(self, tag="user", roles=None):
		suffix = str(random.randint(1000000000, 9999999999))
		mobile = f"91{suffix}"
		email = f"{mobile}@solveninja.org"
		if frappe.db.exists("User", email):
			self._delete_user_rows(email)

		user_dict = {
			"doctype": "User",
			"email": email,
			"first_name": f"Consent-{tag}",
			"mobile_no": mobile,
			"enabled": 1,
			"send_welcome_email": 0,
			"headline": None,
			"banner_image": None,
		}
		if roles:
			user_dict["roles"] = [{"role": r} for r in roles]

		user = frappe.get_doc(user_dict)
		user.insert(ignore_permissions=True)
		self.users.append(user.name)
		return user.name, mobile

	def create_consent_document(self, document_type, version, is_active=1, content=None):
		body = content if content is not None else f"<p>{document_type} {version} test copy</p>"
		doc = frappe.get_doc(
			{
				"doctype": "Consent Document",
				"document_type": document_type,
				"version": version,
				"title": f"Test {document_type} {version}",
				"effective_from": now_datetime(),
				"is_active": is_active,
				"language": "en",
				"content": body,
			}
		)
		doc.insert(ignore_permissions=True)
		self.consent_docs.append((doc.name, document_type))
		return doc

	def _delete_user_rows(self, user_name):
		frappe.db.delete("User Consent", {"user": user_name})
		frappe.db.delete("Ninja Profile", {"name": user_name})
		frappe.db.delete("Notification Settings", {"name": user_name})
		frappe.db.delete("User", {"name": user_name})

	def cleanup(self, initial_active_by_type):
		for uc_name in self.user_consents:
			frappe.db.delete("User Consent", {"name": uc_name})

		for user_name in self.users:
			self._delete_user_rows(user_name)

		for doc_name, _doc_type in reversed(self.consent_docs):
			frappe.db.delete("Consent Document", {"name": doc_name})

		# Restore whichever active Consent Documents existed before the test
		for doc_type, doc_name in initial_active_by_type.items():
			if frappe.db.exists("Consent Document", doc_name):
				frappe.db.set_value("Consent Document", doc_name, "is_active", 1)

		for ir_name in self.integration_requests:
			if frappe.db.exists("Integration Request", ir_name):
				frappe.delete_doc("Integration Request", ir_name, force=True, ignore_permissions=True)

		frappe.db.commit()


class TestConsentCapture(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.factory = ConsentTestFactory()
		self.initial_active = {
			doc_type: frappe.db.get_value(
				"Consent Document", {"document_type": doc_type, "is_active": 1}, "name"
			)
			for doc_type in ("Adult", "Guardian", "Student")
		}
		# Ensure each document type has an active baseline doc
		for doc_type in ("Adult", "Guardian", "Student"):
			if not self.initial_active.get(doc_type):
				self.factory.create_consent_document(doc_type, "v1-test", is_active=1)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.form_dict = frappe._dict()
		self.factory.cleanup(self.initial_active)
		super().tearDown()

	def test_single_active_consent_document_enforcement(self):
		first_doc = self.factory.create_consent_document("Adult", "v-test-1", is_active=1)
		expected_hash = hashlib.sha256(first_doc.content.encode("utf-8")).hexdigest()
		self.assertEqual(first_doc.checksum, expected_hash)

		guardian_before = frappe.db.get_value(
			"Consent Document", {"document_type": "Guardian", "is_active": 1}, "name"
		)
		second_doc = self.factory.create_consent_document("Adult", "v-test-2", is_active=1)

		self.assertEqual(frappe.db.get_value("Consent Document", first_doc.name, "is_active"), 0)
		self.assertEqual(frappe.db.get_value("Consent Document", second_doc.name, "is_active"), 1)
		self.assertEqual(
			frappe.db.get_value("Consent Document", guardian_before, "is_active"),
			1,
		)

		# Referencing second_doc locks document_type, version, and content
		user_name, _ = self.factory.create_user("lock")
		res = capture_user_consent(
			user=user_name,
			consent_type="adult_self",
			channel="web_app",
			age_band="18_plus",
		)
		self.factory.user_consents.append(res["user_consent"])

		second_doc.reload()
		second_doc.content = "<p>Tampered copy</p>"
		with self.assertRaises(ValidationError):
			second_doc.save(ignore_permissions=True)

	def test_user_consent_immutability_and_permissions(self):
		perms = frappe.get_all(
			"DocPerm",
			filters={"parent": "User Consent", "role": "System Manager"},
			fields=["create", "read", "write", "delete", "amend"],
		)
		self.assertEqual(len(perms), 1)
		self.assertEqual(perms[0]["create"], 1)
		self.assertEqual(perms[0]["read"], 1)
		self.assertEqual(perms[0]["write"], 0)
		self.assertEqual(perms[0]["delete"], 0)
		self.assertEqual(perms[0]["amend"], 0)

		user_name, _ = self.factory.create_user("immut")
		res = capture_user_consent(
			user=user_name,
			consent_type="adult_self",
			channel="web_app",
			age_band="18_plus",
		)
		uc = frappe.get_doc("User Consent", res["user_consent"])
		self.factory.user_consents.append(uc.name)

		uc.user_agent = "mutated-agent"
		with self.assertRaises(ValidationError):
			uc.save(ignore_permissions=True)

		# Non-Administrator System Manager cannot write or delete User Consent
		sys_mgr, _ = self.factory.create_user("sysmgr", roles=["System Manager"])
		self.assertFalse(frappe.has_permission("User Consent", "write", doc=uc, user=sys_mgr))
		self.assertFalse(frappe.has_permission("User Consent", "delete", doc=uc, user=sys_mgr))
		frappe.set_user(sys_mgr)
		with self.assertRaises(PermissionError):
			frappe.delete_doc("User Consent", uc.name)

	def test_adult_single_row_creation(self):
		user_name, _ = self.factory.create_user("adult")
		res = capture_user_consent(
			user=user_name,
			consent_type="adult_self",
			channel="web_app",
			age_band="18_plus",
		)
		self.factory.user_consents.append(res["user_consent"])

		self.assertTrue(res["user_consent"].startswith("UC-"))
		self.assertTrue(res["is_consent_complete"])
		self.assertEqual(frappe.db.count("User Consent", {"user": user_name}), 1)

		status = get_user_consent_status(user=user_name)
		self.assertTrue(status["is_consent_complete"])
		self.assertEqual(status["age_band"], "18_plus")
		self.assertEqual(status["missing_consent_types"], [])
		self.assertEqual(len(status["accepted_documents"]), 1)

	def test_repeated_active_consent_returns_existing_row(self):
		user_name, _ = self.factory.create_user("duplicate")
		first_res = capture_user_consent(
			user=user_name,
			consent_type="adult_self",
			channel="web_app",
			age_band="18_plus",
		)
		self.factory.user_consents.append(first_res["user_consent"])
		self.assertFalse(first_res["consent_already_completed"])

		second_res = capture_user_consent(
			user=user_name,
			consent_type="adult_self",
			channel="web_app",
			age_band="18_plus",
		)

		self.assertEqual(second_res["user_consent"], first_res["user_consent"])
		self.assertTrue(second_res["consent_already_completed"])
		self.assertEqual(frappe.db.count("User Consent", {"user": user_name}), 1)

	def test_rejects_invalid_minor_verification(self):
		user_name, _ = self.factory.create_user("session-owner")
		other_user, _ = self.factory.create_user("session-other")
		guardian_res = capture_user_consent(
			user=user_name,
			consent_type="guardian",
			channel="whatsapp_bot",
			age_band="under_18",
			guardian_name="Anita Sharma",
		)
		self.factory.user_consents.append(guardian_res["user_consent"])

		before_ir = set(
			frappe.get_all(
				"Integration Request",
				filters={"integration_request_service": SERVICE_NAME},
				pluck="name",
			)
		)
		with self.assertRaises(ValidationError):
			capture_user_consent(
				user=other_user,
				consent_type="student_self",
				channel="whatsapp_bot",
				age_band="under_18",
			)
		new_irs = set(
			frappe.get_all(
				"Integration Request",
				filters={"integration_request_service": SERVICE_NAME},
				pluck="name",
			)
		) - before_ir
		self.factory.integration_requests.extend(new_irs)

		self.assertEqual(frappe.db.count("User Consent", {"user": user_name}), 1)
		self.assertEqual(frappe.db.count("User Consent", {"user": other_user}), 0)

	def test_web_minor_verification_requires_same_server_ip(self):
		user_name, _ = self.factory.create_user("web-ip")
		guardian_res = capture_user_consent(
			user=user_name,
			consent_type="guardian",
			channel="web_app",
			age_band="under_18",
			guardian_name="Anita Sharma",
			ip_address="203.0.113.10",
		)
		self.factory.user_consents.append(guardian_res["user_consent"])

		with self.assertRaises(ValidationError):
			capture_user_consent(
				user=user_name,
				consent_type="student_self",
				channel="web_app",
				age_band="under_18",
				ip_address="203.0.113.11",
			)

		student_res = capture_user_consent(
			user=user_name,
			consent_type="student_self",
			channel="web_app",
			age_band="under_18",
			ip_address="203.0.113.10",
		)
		self.factory.user_consents.append(student_res["user_consent"])
		self.assertFalse(student_res["consent_already_completed"])
		self.assertTrue(student_res["is_consent_complete"])

	def test_ambiguous_mobile_requires_explicit_child_user(self):
		user_name, mobile = self.factory.create_user("child-one")
		other_user, _ = self.factory.create_user("child-two")

		before_ir = set(
			frappe.get_all(
				"Integration Request",
				filters={"integration_request_service": SERVICE_NAME},
				pluck="name",
			)
		)
		original_get_all = frappe.db.get_all

		def get_all_with_ambiguous_mobile(doctype, *args, **kwargs):
			if doctype == "User" and kwargs.get("pluck") == "name":
				return [user_name, other_user]
			return original_get_all(doctype, *args, **kwargs)

		with patch.object(frappe.db, "get_all", side_effect=get_all_with_ambiguous_mobile):
			with self.assertRaises(ValidationError):
				capture_user_consent(
					mobile=mobile,
					consent_type="adult_self",
					channel="whatsapp_bot",
					age_band="18_plus",
				)
		new_irs = set(
			frappe.get_all(
				"Integration Request",
				filters={"integration_request_service": SERVICE_NAME},
				pluck="name",
			)
		) - before_ir
		self.factory.integration_requests.extend(new_irs)

		res = capture_user_consent(
			user=user_name,
			consent_type="adult_self",
			channel="whatsapp_bot",
			age_band="18_plus",
		)
		self.factory.user_consents.append(res["user_consent"])
		self.assertTrue(res["is_consent_complete"])

	def test_failed_capture_after_insert_rolls_back_consent_row(self):
		user_name, _ = self.factory.create_user("rollback")
		before_ir = set(
			frappe.get_all(
				"Integration Request",
				filters={"integration_request_service": SERVICE_NAME},
				pluck="name",
			)
		)

		with patch(
			"solve_ninja.api.consent.get_user_consent_status",
			side_effect=RuntimeError("status lookup unavailable"),
		):
			with self.assertRaises(RuntimeError):
				capture_user_consent(
					user=user_name,
					consent_type="adult_self",
					channel="web_app",
					age_band="18_plus",
				)

		new_irs = set(
			frappe.get_all(
				"Integration Request",
				filters={"integration_request_service": SERVICE_NAME},
				pluck="name",
			)
		) - before_ir
		self.factory.integration_requests.extend(new_irs)
		self.assertEqual(frappe.db.count("User Consent", {"user": user_name}), 0)

	def test_minor_dual_row_creation_and_completion_transition(self):
		user_name, mobile = self.factory.create_user("minor")

		guardian_res = capture_user_consent(
			mobile=mobile,
			consent_type="guardian",
			channel="whatsapp_bot",
			age_band="under_18",
			guardian_name="Anita Sharma",
			guardian_relationship="Mother",
		)
		self.factory.user_consents.append(guardian_res["user_consent"])

		session_id = guardian_res["consent_session_id"]
		self.assertTrue(session_id)
		uuid.UUID(session_id, version=4)
		self.assertFalse(guardian_res["is_consent_complete"])
		self.assertFalse(guardian_res["consent_already_completed"])

		mid_status = get_user_consent_status(mobile=mobile)
		self.assertFalse(mid_status["is_consent_complete"])
		self.assertEqual(mid_status["age_band"], "under_18")
		self.assertEqual(mid_status["missing_consent_types"], ["student_self"])

		student_res = capture_user_consent(
			user=user_name,
			consent_type="student_self",
			channel="whatsapp_bot",
			age_band="under_18",
		)
		self.factory.user_consents.append(student_res["user_consent"])

		self.assertEqual(student_res["consent_session_id"], session_id)
		self.assertTrue(student_res["is_consent_complete"])
		self.assertFalse(student_res["consent_already_completed"])

		rows = frappe.get_all(
			"User Consent",
			filters={"user": user_name},
			fields=["consent_type", "consent_session_id", "guardian_name"],
		)
		self.assertEqual(len(rows), 2)
		self.assertTrue(all(r.consent_session_id == session_id for r in rows))

	def test_rejects_invalid_channel_age_band_guardian_and_document(self):
		user_name, mobile = self.factory.create_user("invalid")
		inactive_adult = self.factory.create_consent_document("Adult", "v-inactive", is_active=0)
		active_guardian_name = frappe.db.get_value(
			"Consent Document", {"document_type": "Guardian", "is_active": 1}, "name"
		)

		before_ir = set(
			frappe.get_all(
				"Integration Request",
				filters={"integration_request_service": SERVICE_NAME},
				pluck="name",
			)
		)

		# Missing channel even with wa_id in form_dict
		frappe.local.form_dict = frappe._dict({"wa_id": mobile})
		with self.assertRaises(ValidationError):
			capture_user_consent(user=user_name, consent_type="adult_self", age_band="18_plus")

		# Invalid channel
		with self.assertRaises(ValidationError):
			capture_user_consent(
				user=user_name, consent_type="adult_self", channel="sms", age_band="18_plus"
			)

		# Missing / invalid age_band
		with self.assertRaises(ValidationError):
			capture_user_consent(user=user_name, consent_type="adult_self", channel="web_app")

		with self.assertRaises(ValidationError):
			capture_user_consent(
				user=user_name, consent_type="adult_self", channel="web_app", age_band="minor"
			)

		# Blank guardian_name
		with self.assertRaises(ValidationError):
			capture_user_consent(
				user=user_name,
				consent_type="guardian",
				channel="whatsapp_bot",
				age_band="under_18",
				guardian_name="   ",
			)

		# Inactive document
		with self.assertRaises(ValidationError):
			capture_user_consent(
				user=user_name,
				consent_type="adult_self",
				document=inactive_adult.name,
				channel="web_app",
				age_band="18_plus",
			)

		# Mismatched document type
		with self.assertRaises(ValidationError):
			capture_user_consent(
				user=user_name,
				consent_type="adult_self",
				document=active_guardian_name,
				channel="web_app",
				age_band="18_plus",
			)

		after_ir = set(
			frappe.get_all(
				"Integration Request",
				filters={"integration_request_service": SERVICE_NAME},
				pluck="name",
			)
		)
		self.factory.integration_requests.extend(after_ir - before_ir)

	def test_version_bump_invalidates_completeness_preserving_history(self):
		user_name, _ = self.factory.create_user("bump")
		v1_res = capture_user_consent(
			user=user_name,
			consent_type="adult_self",
			channel="web_app",
			age_band="18_plus",
		)
		self.factory.user_consents.append(v1_res["user_consent"])
		self.assertTrue(get_user_consent_status(user=user_name)["is_consent_complete"])

		# Bump active Adult document to v2
		v2_doc = self.factory.create_consent_document("Adult", "v2-bump-test", is_active=1)

		bumped_status = get_user_consent_status(user=user_name)
		self.assertFalse(bumped_status["is_consent_complete"])
		self.assertEqual(bumped_status["age_band"], "18_plus")
		self.assertEqual(bumped_status["missing_consent_types"], ["adult_self"])
		self.assertEqual(bumped_status["accepted_documents"], [])

		# Historical row remains intact
		self.assertTrue(frappe.db.exists("User Consent", v1_res["user_consent"]))

		# Accepting v2 completes consent without overwriting v1
		v2_res = capture_user_consent(
			user=user_name,
			consent_type="adult_self",
			channel="web_app",
			age_band="18_plus",
		)
		self.factory.user_consents.append(v2_res["user_consent"])
		self.assertTrue(v2_res["is_consent_complete"])
		self.assertEqual(frappe.db.count("User Consent", {"user": user_name}), 2)
		self.assertEqual(
			frappe.db.get_value("User Consent", v2_res["user_consent"], "consent_document"),
			v2_doc.name,
		)

	def test_integration_request_logged_on_failure(self):
		user_name, _ = self.factory.create_user("irlog")
		before_ir = set(
			frappe.get_all(
				"Integration Request",
				filters={"integration_request_service": SERVICE_NAME},
				pluck="name",
			)
		)

		with self.assertRaises(ValidationError):
			capture_user_consent(
				user=user_name,
				consent_type="guardian",
				channel="whatsapp_bot",
				age_band="under_18",
			)

		after_ir = set(
			frappe.get_all(
				"Integration Request",
				filters={"integration_request_service": SERVICE_NAME},
				pluck="name",
			)
		)
		new_irs = list(after_ir - before_ir)
		self.factory.integration_requests.extend(new_irs)
		self.assertEqual(len(new_irs), 1)

		ir_doc = frappe.get_doc("Integration Request", new_irs[0])
		self.assertEqual(ir_doc.status, "Failed")
		self.assertIn("guardian_name", ir_doc.error or "")
