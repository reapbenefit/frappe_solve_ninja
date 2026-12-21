# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import hashlib

import frappe
from frappe import _
from frappe.model.document import Document

NOTE_MAX = 160


class ActionSkillReview(Document):
	def validate(self):
		if not self.event or not frappe.db.exists("Events", self.event):
			frappe.throw(_("Event not found"), frappe.DoesNotExistError)
		if not self.badge or not frappe.db.exists("Badge", self.badge):
			frappe.throw(_("Badge not found"), frappe.ValidationError)

		owner = frappe.db.get_value("Events", self.event, "user")
		if not owner or self.user != owner:
			frappe.throw(_("User must be the action owner"), frappe.ValidationError)

		if self.status not in ("Agreed", "Disagreed"):
			frappe.throw(_("Status must be Agreed or Disagreed"), frappe.ValidationError)

		self.suggested_skill = (self.suggested_skill or "").strip()
		self.suggested_note = (self.suggested_note or "").strip()
		self.suggestion_kind = (self.suggestion_kind or "").strip()

		if self.status == "Agreed":
			if self.suggested_skill or self.suggested_note or self.suggestion_kind:
				frappe.throw(_("An agreed review cannot include a suggestion"), frappe.ValidationError)
		else:
			_validate_suggestion(self.badge, self.suggested_skill, self.suggested_note, self.suggestion_kind)

		self.review_key = hashlib.sha256(f"{self.event}\n{self.badge}".encode()).hexdigest()
		existing = frappe.db.exists(
			"Action Skill Review",
			{"review_key": self.review_key, "name": ["!=", self.name or ""]},
		)
		if existing:
			frappe.throw(_("A review for this skill already exists"), frappe.ValidationError)


def _validate_suggestion(badge, suggested_skill, suggested_note, suggestion_kind):
	if len(suggested_note) > NOTE_MAX:
		frappe.throw(_("Suggested note must be 160 characters or fewer"), frappe.ValidationError)
	if suggested_skill and suggested_note:
		frappe.throw(_("Send either a suggested skill or a note, not both"), frappe.ValidationError)
	if suggestion_kind not in ("", "skill", "other"):
		frappe.throw(_("Suggestion kind must be skill, other, or blank"), frappe.ValidationError)

	if not suggestion_kind and not suggested_skill and not suggested_note:
		return
	if suggestion_kind == "skill" or (not suggestion_kind and suggested_skill):
		if not suggested_skill or suggested_note:
			frappe.throw(_("A skill suggestion needs a suggested skill and no note"), frappe.ValidationError)
		if not frappe.db.exists("Badge", suggested_skill):
			frappe.throw(_("Suggested skill not found"), frappe.ValidationError)
		if suggested_skill == badge:
			frappe.throw(_("Suggested skill cannot be the skill being reviewed"), frappe.ValidationError)
		return
	if suggestion_kind == "other" or (not suggestion_kind and suggested_note):
		if not suggested_note or suggested_skill:
			frappe.throw(_("A note suggestion needs a note and no suggested skill"), frappe.ValidationError)
		return
	frappe.throw(_("Suggestion does not match the suggestion kind"), frappe.ValidationError)
