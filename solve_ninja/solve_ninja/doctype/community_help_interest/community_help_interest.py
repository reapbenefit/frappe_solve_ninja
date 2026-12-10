# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class CommunityHelpInterest(Document):
	def validate(self):
		if isinstance(self.how_can_help, str):
			self.how_can_help = self.how_can_help.strip()

		if not self.how_can_help or len(self.how_can_help) < 15:
			frappe.throw("Please describe how you can help (at least 15 characters)")

		if not self.help_request or not frappe.db.exists("Community Help Request", self.help_request):
			frappe.throw("Invalid help request")

		request_user, request_status = frappe.db.get_value(
			"Community Help Request",
			self.help_request,
			["user", "status"],
		) or (None, None)

		if self.status == "Active" and request_status == "Closed":
			frappe.throw("This help request is closed")

		if self.user and request_user and self.user == request_user:
			frappe.throw("You cannot express interest on your own help request")

		# One interest document per (help_request, user)
		existing = frappe.db.exists(
			"Community Help Interest",
			{
				"help_request": self.help_request,
				"user": self.user,
				"name": ["!=", self.name or ""],
			},
		)
		if existing:
			frappe.throw("You already have an interest record for this request")


