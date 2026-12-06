# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
	"""
	Add profile self-edit fields on User Metadata:
	tagline + experience / education / interests child tables.

	Child DocTypes live in solve_ninja; User Metadata (samaaja) is extended
	via Custom Fields only — no samaaja schema edit.
	"""
	create_custom_fields(
		{
			"User Metadata": [
				{
					"fieldname": "profile_portfolio_section",
					"fieldtype": "Section Break",
					"label": "Profile Portfolio",
					"insert_after": "summary",
					"collapsible": 1,
				},
				{
					"fieldname": "tagline",
					"fieldtype": "Data",
					"label": "Tagline",
					"insert_after": "profile_portfolio_section",
					"description": "Manual profile tagline (separate from User.headline).",
				},
				{
					"fieldname": "experience",
					"fieldtype": "Table",
					"label": "Experience",
					"options": "User Experience",
					"insert_after": "tagline",
				},
				{
					"fieldname": "education",
					"fieldtype": "Table",
					"label": "Education",
					"options": "User Education",
					"insert_after": "experience",
				},
				{
					"fieldname": "interests",
					"fieldtype": "Table",
					"label": "Interests",
					"options": "User Interest",
					"insert_after": "education",
				},
			]
		},
		update=True,
	)
