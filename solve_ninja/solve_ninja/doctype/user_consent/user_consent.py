# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


CONSENT_TYPE_DOCUMENT_MAP = {
	"adult_self": "Adult",
	"guardian": "Guardian",
	"student_self": "Student",
}

CONSENT_TYPE_AGE_BAND_MAP = {
	"adult_self": "18_plus",
	"guardian": "under_18",
	"student_self": "under_18",
}


class UserConsent(Document):
	"""Append-only audit ledger capturing user and guardian legal consent records."""

	def before_validate(self):
		if not self.is_new():
			return

		if not self.consented_at:
			self.consented_at = now_datetime()
		if not self.status:
			self.status = "Accepted"

		if self.consent_document:
			doc_meta = frappe.db.get_value(
				"Consent Document",
				self.consent_document,
				["document_type", "version"],
				as_dict=True,
			)
			if doc_meta:
				if not self.document_type:
					self.document_type = doc_meta.document_type
				if not self.document_version:
					self.document_version = doc_meta.version

	def validate(self):
		self._assert_append_only()
		self._validate_document_match()
		self._validate_conditional_requirements()

	def before_save(self):
		self._assert_append_only()

	def _assert_append_only(self):
		if not self.is_new():
			frappe.throw(_("User Consent records are append-only and cannot be modified."))

	def _validate_document_match(self):
		expected_doc_type = CONSENT_TYPE_DOCUMENT_MAP.get(self.consent_type)
		if not expected_doc_type:
			frappe.throw(_("Invalid Consent Type: {0}").format(self.consent_type))

		expected_age_band = CONSENT_TYPE_AGE_BAND_MAP[self.consent_type]
		if self.age_band_at_consent != expected_age_band:
			frappe.throw(
				_("Consent Type {0} requires age band {1}.").format(
					self.consent_type, expected_age_band
				)
			)

		doc_meta = frappe.db.get_value(
			"Consent Document",
			self.consent_document,
			["document_type", "version", "is_active"],
			as_dict=True,
		)
		if not doc_meta:
			frappe.throw(_("Consent Document {0} does not exist.").format(self.consent_document))

		if not doc_meta.is_active:
			frappe.throw(
				_("Consent Document {0} is not active and cannot accept new consents.").format(
					self.consent_document
				)
			)

		if doc_meta.document_type != expected_doc_type:
			frappe.throw(
				_("Consent Document {0} has type {1}, expected {2} for {3}.").format(
					self.consent_document,
					doc_meta.document_type,
					expected_doc_type,
					self.consent_type,
				)
			)

		if self.document_type != doc_meta.document_type:
			frappe.throw(
				_("Document Type must match the linked Consent Document ({0}).").format(
					doc_meta.document_type
				)
			)

		if self.document_version != doc_meta.version:
			frappe.throw(
				_("Document Version must match the linked Consent Document ({0}).").format(
					doc_meta.version
				)
			)

	def _validate_conditional_requirements(self):
		if self.consent_type in ("guardian", "student_self") and not (self.consent_session_id or "").strip():
			frappe.throw(
				_("Consent Session ID is required for {0} consent.").format(self.consent_type)
			)

		if self.consent_type == "guardian" and not (self.guardian_name or "").strip():
			frappe.throw(_("Guardian Name is required when Consent Type is guardian."))


def on_doctype_update():
	"""Create PostgreSQL-compatible indexes with explicit names on tabUser Consent."""
	frappe.db.add_index("User Consent", ["user"], index_name="user_consent_user_idx")
	frappe.db.add_index(
		"User Consent", ["consent_session_id"], index_name="user_consent_session_id_idx"
	)
	frappe.db.add_index(
		"User Consent",
		["user", "consent_type", "status"],
		index_name="user_consent_user_type_status_idx",
	)
