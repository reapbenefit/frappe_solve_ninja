import frappe
from frappe.permissions import setup_custom_perms

PUBLIC_ROLES = ("Guest", "All", "Desk User")
# Staff who pick a person in Desk forms. "Desk User" is too wide: many members have it.
STAFF_ROLES = ("Mentor", "Mentorship Manager", "Communication Manager", "Solve Event Creator", "Organisation Manager")


def execute():
	"""Members and visitors must not list users (the ID is a phone number) or edit reviews."""
	setup_custom_perms("User")
	for doctype in ("User", "Ninja Profile", "Events Review"):
		frappe.db.delete("Custom DocPerm", {"parent": doctype, "role": ["in", PUBLIC_ROLES], "permlevel": 0})

	for role in STAFF_ROLES:
		if not frappe.db.exists("Role", role) or frappe.db.exists(
			"Custom DocPerm", {"parent": "User", "role": role, "permlevel": 0}
		):
			continue
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "User",
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": role,
				"permlevel": 0,
				"select": 1,
				"read": 0,
				"export": 0,
			}
		).insert(ignore_permissions=True)

	for doctype in ("User", "Ninja Profile", "Events Review"):
		frappe.clear_cache(doctype=doctype)
