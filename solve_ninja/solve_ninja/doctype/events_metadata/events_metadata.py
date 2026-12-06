# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class EventsMetadata(Document):
	def validate(self):
		if not self.event:
			frappe.throw(_("Event is required"), frappe.ValidationError)

		if not frappe.db.exists("Events", self.event):
			frappe.throw(_("Event does not exist"), frappe.DoesNotExistError)

		event_user = frappe.db.get_value("Events", self.event, "user")
		if not event_user:
			frappe.throw(_("Event has no owner"), frappe.ValidationError)

		# Keep user in sync with Events.user (email).
		self.user = event_user
