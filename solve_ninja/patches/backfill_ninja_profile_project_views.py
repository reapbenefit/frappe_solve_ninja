# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""Backfill Ninja Profile.project_views from Events Metadata.view_count sums."""

import frappe
from frappe.utils import cint


def execute():
	if not frappe.db.exists("DocType", "Ninja Profile"):
		return
	if not frappe.db.has_column("Ninja Profile", "project_views"):
		return
	if not frappe.db.has_column("Events Metadata", "view_count"):
		return

	rows = frappe.db.sql(
		"""
		SELECT e.user AS user_name, COALESCE(SUM(COALESCE(m.view_count, 0)), 0) AS total_views
		FROM `tabEvents Metadata` m
		INNER JOIN `tabEvents` e ON e.name = m.event
		WHERE e.user IS NOT NULL AND e.user != ''
		GROUP BY e.user
		""",
		as_dict=True,
	)
	for row in rows:
		user_name = row.user_name
		if not user_name or not frappe.db.exists("Ninja Profile", user_name):
			continue
		frappe.db.set_value(
			"Ninja Profile",
			user_name,
			"project_views",
			cint(row.total_views),
			update_modified=False,
		)
