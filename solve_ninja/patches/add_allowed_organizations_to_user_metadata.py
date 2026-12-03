import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
	"""
	Add Organisation Manager multi-org assignment table on User Metadata.

	Primary membership remains User Metadata.org_id. Extra section orgs for
	Organisation Manager dashboards go in allowed_organizations.
	"""
	create_custom_fields(
		{
			"User Metadata": [
				{
					"fieldname": "organisation_manager_section",
					"fieldtype": "Section Break",
					"label": "Organisation Manager Access",
					"insert_after": "org_id",
					"collapsible": 1,
				},
				{
					"fieldname": "allowed_organizations",
					"fieldtype": "Table",
					"label": "Additional Organizations",
					"options": "Organisation Manager Organization",
					"insert_after": "organisation_manager_section",
					"description": "Extra orgs for Organisation Manager partner dashboard access.",
				},
			]
		},
		update=True,
	)

	# Re-sync existing managers so permissions stay aligned after the field exists.
	from solve_ninja.doc_events.user import sync_organisation_manager_permission
	from solve_ninja.doc_events.user import ORGANISATION_MANAGER_ROLE

	managers = frappe.get_all(
		"Has Role",
		filters={"role": ORGANISATION_MANAGER_ROLE, "parenttype": "User"},
		pluck="parent",
	)
	for user in managers:
		sync_organisation_manager_permission(user)
