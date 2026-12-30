import frappe

from solve_ninja.access import hide_private


@frappe.whitelist(allow_guest=True)
def get_opportunity_type(opportunity_title):
    doc = frappe.get_doc("Opportunity Template", {"title": opportunity_title})
    return doc.opp_type

@frappe.whitelist(allow_guest=True)
def get_opportunity_by_route(opportunity_route):
    return hide_private(frappe.get_doc("Opportunity Template", {"route": opportunity_route}))

@frappe.whitelist(allow_guest=True)
def get_opportunity_by_title(opportunity_title):
    return hide_private(frappe.get_doc("Opportunity Template", {"title": opportunity_title}))

@frappe.whitelist(allow_guest=True)
def get_opportunity_doc(opportunity_type):
    # The record also holds the reviewer's email, so return only what is public.
    doc = frappe.get_doc("Opportunity Type", {"type": opportunity_type})
    return {"name": doc.name, "type": doc.type}
