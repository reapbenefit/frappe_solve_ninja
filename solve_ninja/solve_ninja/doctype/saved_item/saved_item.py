# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

ITEM_TYPE_DOCTYPE = {
	"action": "Events",
	"event": "Solve Event",
}


class SavedItem(Document):
	def validate(self):
		if self.item_type not in ITEM_TYPE_DOCTYPE:
			frappe.throw(_("Invalid item_type"), frappe.ValidationError)

		if not self.user or not self.item_id:
			frappe.throw(_("User and item_id are required"), frappe.ValidationError)

		self.item_id = str(self.item_id).strip()
		target_dt = ITEM_TYPE_DOCTYPE[self.item_type]
		if not frappe.db.exists(target_dt, self.item_id):
			frappe.throw(_("{0} not found").format(target_dt), frappe.DoesNotExistError)

		existing = frappe.db.exists(
			"Saved Item",
			{
				"user": self.user,
				"item_type": self.item_type,
				"item_id": self.item_id,
				"name": ["!=", self.name or ""],
			},
		)
		if existing:
			frappe.throw(_("Already saved"), frappe.ValidationError)
