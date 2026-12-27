import frappe


def execute():
	"""Visitors must not choose their own role on a public sign-up form."""
	forms = frappe.get_all("Web Form", {"doc_type": "User"}, pluck="name")
	if not forms:
		return
	frappe.db.delete(
		"Web Form Field",
		{"parent": ["in", forms], "fieldname": ["in", ("role_profile_name", "role_profiles", "roles", "user_type")]},
	)
	frappe.clear_cache()
