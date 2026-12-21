# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import hashlib

import frappe
from frappe import _
from frappe.model.document import Document


IMMUTABLE_WHEN_REFERENCED_FIELDS = ("document_type", "version", "content")


class ConsentDocument(Document):
	"""Versioned legal consent document with single-active enforcement per document type."""

	def validate(self):
		self._validate_content_or_file()
		self._validate_immutable_if_referenced()
		self._set_checksum_if_blank()

	def on_update(self):
		self._enforce_single_active_per_type()

	def _validate_content_or_file(self):
		has_content = bool((self.content or "").strip())
		has_file = bool((self.file or "").strip())
		if not has_content and not has_file:
			frappe.throw(_("Either Content or File must be provided for a Consent Document."))

	def _set_checksum_if_blank(self):
		content = self.content or ""
		if content.strip() and not (self.checksum or "").strip():
			self.checksum = hashlib.sha256(content.encode("utf-8")).hexdigest()

	def _validate_immutable_if_referenced(self):
		if self.is_new():
			return
		if not frappe.db.exists("DocType", "User Consent"):
			return
		if not frappe.db.exists("User Consent", {"consent_document": self.name}):
			return

		previous = self.get_doc_before_save()
		if not previous:
			previous = frappe.db.get_value(
				"Consent Document",
				self.name,
				list(IMMUTABLE_WHEN_REFERENCED_FIELDS),
				as_dict=True,
			)
		if not previous:
			return

		changed = [
			field
			for field in IMMUTABLE_WHEN_REFERENCED_FIELDS
			if (previous.get(field) or "") != (self.get(field) or "")
		]
		if changed:
			frappe.throw(
				_(
					"Cannot modify {0} on Consent Document {1} because it is already referenced by User Consent records. Create a new version instead."
				).format(", ".join(changed), self.name)
			)

	def _enforce_single_active_per_type(self):
		if not self.is_active:
			return

		table = frappe.qb.DocType("Consent Document")
		(
			frappe.qb.update(table)
			.set(table.is_active, 0)
			.where(
				(table.document_type == self.document_type)
				& (table.name != self.name)
				& (table.is_active == 1)
			)
		).run()
