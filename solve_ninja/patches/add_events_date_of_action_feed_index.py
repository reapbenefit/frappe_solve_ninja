# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe


def execute():
	"""
	Support community public actions feed ordering:
	(date_of_action IS NULL), date_of_action DESC, creation DESC
	across all users (existing indexes are user-scoped).
	"""
	frappe.db.add_index(
		"Events",
		["date_of_action", "creation"],
		index_name="events_date_of_action_creation_idx",
	)
