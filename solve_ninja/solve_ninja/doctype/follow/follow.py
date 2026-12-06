# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class Follow(Document):
	def validate(self):
		if frappe.session.user == "Guest":
			frappe.throw(_("Login required"), frappe.PermissionError)

		if not self.source_user or not self.target_user:
			frappe.throw(_("Source user and target user are required"), frappe.ValidationError)

		if self.source_user == self.target_user:
			frappe.throw(_("You cannot follow yourself"), frappe.ValidationError)

		target = frappe.db.get_value(
			"User", self.target_user, ["name", "enabled"], as_dict=True
		)
		if not target or not target.enabled:
			frappe.throw(_("User does not exist or is disabled"), frappe.ValidationError)

		# Autoname uses emails; reject pairs that would exceed the name length limit.
		pair_name = f"{self.source_user}-{self.target_user}"
		if len(pair_name) > 140:
			frappe.throw(
				_("Follow relationship name is too long. Use shorter user identifiers."),
				frappe.ValidationError,
			)
