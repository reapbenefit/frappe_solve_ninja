import frappe

DOCTYPES = ("Adda Room", "Success Story", "Skill Based Projects", "Mentorship Request")


def execute():
	"""Visitors get these through our own functions, so they need no direct access to the records."""
	for doctype in DOCTYPES:
		frappe.db.delete("Custom DocPerm", {"parent": doctype, "role": "Guest"})
		frappe.clear_cache(doctype=doctype)
