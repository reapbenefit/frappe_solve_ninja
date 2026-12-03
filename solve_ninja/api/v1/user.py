import frappe
from samaaja.api.common import custom_response

from solve_ninja.api.v1.ninja_query_utils import ORGANISATION_MANAGER_ROLE, SYSTEM_MANAGER_ROLE
from solve_ninja.doc_events.user import get_organisation_manager_allowed_orgs


def _organization_details(org_ids):
	details = []
	for org_id in org_ids or []:
		org_name = frappe.db.get_value("User Organization", org_id, "org_name") or org_id
		details.append({"org_id": org_id, "org_name": org_name})
	return details


def _resolve_dashboard_title(user, primary_org_name=""):
	"""
	Board title for partner dashboard header.

	Priority: User Metadata.dashboard_title → Partner.partner_name → primary org name.
	"""
	if not user or not frappe.db.exists("User Metadata", user):
		return primary_org_name or ""

	fields = ["org_id"]
	if frappe.db.has_column("User Metadata", "dashboard_title"):
		fields.append("dashboard_title")
	if frappe.db.has_column("User Metadata", "partner"):
		fields.append("partner")

	meta = frappe.db.get_value("User Metadata", user, fields, as_dict=True) or {}
	dashboard_title = str(meta.get("dashboard_title") or "").strip()
	if dashboard_title:
		return dashboard_title

	partner = str(meta.get("partner") or "").strip()
	if partner:
		partner_name = frappe.db.get_value("Partner", partner, "partner_name") or partner
		if partner_name:
			return str(partner_name).strip()

	return primary_org_name or ""


@frappe.whitelist()
def get_session_context():
	"""
	Return roles + organization scope for the logged-in user.

	Used by the partner dashboard to build the section multi-select.
	Organisation Managers receive allowed_organizations from primary org_id plus
	any additional rows in User Metadata.allowed_organizations.
	"""
	try:
		user = frappe.session.user
		if not user or user == "Guest":
			return custom_response(
				message="Not permitted",
				data=None,
				status_code=403,
				error="Not permitted",
			)

		roles = frappe.get_roles(user)
		is_organisation_manager = ORGANISATION_MANAGER_ROLE in roles
		is_system_manager = SYSTEM_MANAGER_ROLE in roles

		primary_org = frappe.db.get_value("User Metadata", user, "org_id")
		allowed = []
		if is_organisation_manager:
			allowed = get_organisation_manager_allowed_orgs(user)
		elif primary_org:
			allowed = [primary_org]

		organizations = _organization_details(allowed)
		primary = organizations[0] if organizations else None
		primary_org_name = (primary or {}).get("org_name") or ""
		dashboard_title = _resolve_dashboard_title(user, primary_org_name=primary_org_name)

		return custom_response(
			message="Session context retrieved successfully",
			data={
				"user": user,
				"roles": roles,
				"is_organisation_manager": is_organisation_manager,
				"is_organization_manager": is_organisation_manager,
				"is_system_manager": is_system_manager,
				"organization": dashboard_title or primary_org_name,
				"org_id": (primary or {}).get("org_id") or "",
				"org_name": primary_org_name,
				"dashboard_title": dashboard_title,
				"allowed_organizations": organizations,
			},
			status_code=200,
			error=None,
		)
	except Exception as e:
		frappe.log_error(title="get_session_context failed", message=frappe.get_traceback())
		return custom_response(
			message="Failed to retrieve session context",
			data=None,
			status_code=500,
			error=str(e),
		)
