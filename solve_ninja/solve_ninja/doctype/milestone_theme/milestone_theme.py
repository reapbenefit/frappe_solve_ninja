# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class MilestoneTheme(Document):
	def validate(self):
		self._validate_unique_categories_in_row()
		self._validate_category_not_mapped_elsewhere()

	def on_update(self):
		clear_milestone_theme_cache()

	def after_insert(self):
		clear_milestone_theme_cache()

	def on_trash(self):
		clear_milestone_theme_cache()

	def _validate_unique_categories_in_row(self):
		seen = set()
		for row in self.categories or []:
			category = (row.event_category or "").strip()
			if not category:
				continue
			if category in seen:
				frappe.throw(
					_("Event Category {0} is listed more than once on this theme").format(category),
					frappe.ValidationError,
				)
			seen.add(category)

	def _validate_category_not_mapped_elsewhere(self):
		categories = [
			(row.event_category or "").strip()
			for row in (self.categories or [])
			if (row.event_category or "").strip()
		]
		if not categories:
			return

		duplicates = frappe.db.sql(
			"""
			SELECT parent, event_category
			FROM `tabMilestone Theme Category`
			WHERE event_category IN %(categories)s
				AND parent != %(parent)s
			""",
			{"categories": categories, "parent": self.name or ""},
			as_dict=True,
		)
		if duplicates:
			parts = [f"{row.event_category} → {row.parent}" for row in duplicates]
			frappe.throw(
				_("Event Category already mapped to another Milestone Theme: {0}").format(
					", ".join(parts)
				),
				frappe.ValidationError,
			)


def clear_milestone_theme_cache():
	frappe.cache().delete_value("milestone_theme_catalog_v1")
