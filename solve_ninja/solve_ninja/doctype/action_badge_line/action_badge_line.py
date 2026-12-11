# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import hashlib

import frappe
from frappe import _
from frappe.model.document import Document


class ActionBadgeLine(Document):
	def validate(self):
		if not self.event or not frappe.db.exists("Events", self.event):
			frappe.throw(_("Event not found"), frappe.DoesNotExistError)
		if not self.badge:
			frappe.throw(_("Badge is required"), frappe.ValidationError)

		self.line_key = hashlib.sha256(f"{self.event}\n{self.badge}".encode()).hexdigest()
		existing = frappe.db.exists(
			"Action Badge Line",
			{"line_key": self.line_key, "name": ["!=", self.name or ""]},
		)
		if existing:
			frappe.throw(_("A line for this badge already exists"), frappe.ValidationError)
