# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""Seed the 9 Marketplace Milestone Themes and Event Category mappings."""

import frappe

from solve_ninja.solve_ninja.doctype.milestone_theme.milestone_theme import (
	clear_milestone_theme_cache,
)

# title, color, icon, sort_order, mapped Event Category names
THEME_SEED = [
	(
		"Waste & Cleanliness",
		"#c2783b",
		"book",
		1,
		[
			"Waste",
			"Solid Waste Management",
			"Solid Waste Collection",
			"Solid Waste Disposal",
			"Garbage Dumps",
			"Hazardous Waste",
			"Recycling",
			"Sanitation",
		],
	),
	(
		"Water & Flooding",
		"#0284c7",
		"book",
		2,
		["Water", "Water Resources", "Floods", "Rainfall", "Borewell"],
	),
	(
		"Roads & Safety",
		"#9f1239",
		"book",
		3,
		["Traffic/road", "Street Lights", "Street audit", "Harassment Zone"],
	),
	(
		"Trees, Heat & Air",
		"#0f766e",
		"book",
		4,
		["Tree Tracking", "Air", "Air Quality", "Stubble Burning"],
	),
	(
		"Parks & Public Places",
		"#a16207",
		"book",
		5,
		["Public Park", "Public asset"],
	),
	(
		"Working with Local Govt.",
		"#7c3aed",
		"book",
		6,
		[
			"Public Institutions",
			"Government Infrastructure",
			"Schemes",
			"Policy",
			"Anganwadi centre",
			"Electricity",
		],
	),
	(
		"Community Engagement",
		"#64748b",
		"book",
		7,
		[
			"Citizen Initiatives",
			"Community Building",
			"Relief Centers",
			"Health",
			"Livelihood",
		],
	),
	(
		"Civic Technology",
		"#4f46e5",
		"book",
		8,
		["Civic", "Crowdsourced Data", "Civic-Environmental Data", "Audit"],
	),
	(
		"Unsure",
		"#9ca3af",
		"book",
		9,
		["Other"],
	),
]


def _existing_event_categories(names):
	if not names:
		return set()
	rows = frappe.get_all(
		"Event Category",
		filters={"name": ["in", list(names)]},
		pluck="name",
	)
	return set(rows)


def _upsert_theme(title, color, icon, sort_order, category_names):
	existing_categories = _existing_event_categories(category_names)
	# Skip categories that are already owned by a different theme.
	claimed = {}
	if existing_categories:
		claimed = {
			row.event_category: row.parent
			for row in frappe.get_all(
				"Milestone Theme Category",
				filters={"event_category": ["in", list(existing_categories)]},
				fields=["event_category", "parent"],
			)
			if row.event_category
		}

	child_rows = []
	for category in category_names:
		if category not in existing_categories:
			continue
		owner = claimed.get(category)
		if owner and owner != title:
			continue
		child_rows.append({"event_category": category})

	values = {
		"title": title,
		"color": color,
		"icon": icon,
		"sort_order": sort_order,
		"is_active": 1,
	}

	if frappe.db.exists("Milestone Theme", title):
		doc = frappe.get_doc("Milestone Theme", title)
		doc.update(values)
		doc.set("categories", [])
		for row in child_rows:
			doc.append("categories", row)
		doc.flags.ignore_permissions = True
		doc.save()
	else:
		doc = frappe.get_doc(
			{
				"doctype": "Milestone Theme",
				**values,
				"categories": child_rows,
			}
		)
		doc.flags.ignore_permissions = True
		doc.insert()


def execute():
	if not frappe.db.exists("DocType", "Milestone Theme"):
		return
	if not frappe.db.exists("DocType", "Event Category"):
		return

	for title, color, icon, sort_order, categories in THEME_SEED:
		_upsert_theme(title, color, icon, sort_order, categories)

	clear_milestone_theme_cache()
