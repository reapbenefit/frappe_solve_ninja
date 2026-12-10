# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

"""
Marketplace onboarding interests on User Metadata.

Stores selected Milestone Themes (max 3 at API layer) + completion flag
so /m/interests is shown only once. Separate from free-text profile interests.
"""

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
	create_custom_fields(
		{
			"User Metadata": [
				{
					"fieldname": "marketplace_onboarding_section",
					"fieldtype": "Section Break",
					"label": "Marketplace Onboarding",
					"insert_after": "interests",
					"collapsible": 1,
				},
				{
					"default": "0",
					"fieldname": "marketplace_onboarding_completed",
					"fieldtype": "Check",
					"label": "Marketplace Onboarding Completed",
					"insert_after": "marketplace_onboarding_section",
					"description": "Set when the user finishes or skips /m/interests.",
				},
				{
					"fieldname": "marketplace_onboarding_completed_on",
					"fieldtype": "Datetime",
					"label": "Marketplace Onboarding Completed On",
					"insert_after": "marketplace_onboarding_completed",
					"read_only": 1,
				},
				{
					"default": "0",
					"fieldname": "marketplace_just_exploring",
					"fieldtype": "Check",
					"label": "Just Exploring",
					"insert_after": "marketplace_onboarding_completed_on",
				},
				{
					"fieldname": "onboarding_interests",
					"fieldtype": "Table",
					"label": "Onboarding Interests",
					"options": "User Onboarding Interest",
					"insert_after": "marketplace_just_exploring",
					"description": "Milestone Themes chosen during Marketplace interests onboarding (max 3).",
				},
			]
		},
		update=True,
	)
