import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
	"""
	Add Dashboard Title on User Metadata for Organisation Manager partner boards.

	Used as the partner dashboard header label. Falls back to Partner name, then
	primary organization name, when empty.
	"""
	insert_after = "allowed_organizations"
	if not frappe.db.exists(
		"Custom Field", {"dt": "User Metadata", "fieldname": "allowed_organizations"}
	):
		insert_after = "organisation_manager_section"
	if not frappe.db.exists(
		"Custom Field",
		{"dt": "User Metadata", "fieldname": "organisation_manager_section"},
	):
		insert_after = "org_id"

	create_custom_fields(
		{
			"User Metadata": [
				{
					"fieldname": "dashboard_title",
					"fieldtype": "Data",
					"label": "Dashboard Title",
					"insert_after": insert_after,
					"description": "Board title for partner dashboard header (e.g. college name).",
				},
			]
		},
		update=True,
	)
