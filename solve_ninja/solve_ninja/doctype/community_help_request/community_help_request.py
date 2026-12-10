# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime


class CommunityHelpRequest(Document):
	def validate(self):
		self._normalize_text_fields()
		self._ensure_title()
		self._validate_location()
		self._validate_guidelines()
		self._stamp_guidelines_accepted_on()

	def _normalize_text_fields(self):
		for fieldname in ("need_help_with", "support_needed", "title"):
			value = self.get(fieldname)
			if isinstance(value, str):
				self.set(fieldname, value.strip())

	def _ensure_title(self):
		need = (self.need_help_with or "").strip()
		if not self.title and need:
			self.title = need if len(need) <= 90 else f"{need[:87]}…"
		elif self.title:
			title = self.title.strip()
			self.title = title if len(title) <= 90 else f"{title[:87]}…"

	def _validate_location(self):
		if self.state and not frappe.db.exists("Samaaja States", self.state):
			frappe.throw(f"Invalid state: {self.state}")
		if self.city and not frappe.db.exists("Samaaja Cities", self.city):
			frappe.throw(f"Invalid city: {self.city}")
		if self.city and self.state:
			city_state = frappe.db.get_value("Samaaja Cities", self.city, "state")
			if city_state and city_state != self.state:
				frappe.throw(f"City '{self.city}' does not belong to state '{self.state}'")

	def _validate_guidelines(self):
		if not self.guidelines_accepted:
			frappe.throw("Guidelines must be accepted before submitting a help request")

	def _stamp_guidelines_accepted_on(self):
		if self.guidelines_accepted and not self.guidelines_accepted_on:
			self.guidelines_accepted_on = now_datetime()
