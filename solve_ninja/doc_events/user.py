# Copyright (c) 2025, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from samaaja.overrides.user import username as samaaja_generate_username

ORGANISATION_MANAGER_ROLE = "Organisation Manager"
SYSTEM_MANAGER_ROLE = "System Manager"
USER_ORGANIZATION_DOCTYPE = "User Organization"


def after_insert(doc, method):
    create_solve_ninja(doc)

def regenerate_username_on_firstname_change(doc, method):
    """
    Regenerate username using Samaaja's username logic when first_name changes.
    This runs only for existing users; new user creation continues to use
    Samaaja's own hooks.
    """
    # Skip new documents so that Samaaja continues to own username creation
    if doc.is_new():
        return

    # Optionally skip system users
    if doc.name == "Administrator":
        return

    # Check if first_name actually changed compared to the persisted value
    existing_first_name = frappe.db.get_value("User", doc.name, "first_name")
    if existing_first_name == doc.first_name:
        return

    # Clear current username so Samaaja's handler regenerates it
    doc.username = None
    samaaja_generate_username(doc, method)

def after_rename(doc, method, old_name, new_name, merge=False):
    """
    Handle cascading updates when a User is renamed.
    Updates Ninja Profile, User Metadata, and all Events records.
    """
    # Skip if merging users (handled differently by Frappe core)
    if merge:
        return
    
    # 1. Rename Ninja Profile if it exists
    if frappe.db.exists("Ninja Profile", old_name):
        frappe.rename_doc("Ninja Profile", old_name, new_name, 
                        force=True, show_alert=False)
        frappe.logger().info(f"Renamed Ninja Profile from {old_name} to {new_name}")
    
    # 2. Rename User Metadata if it exists
    if frappe.db.exists("User Metadata", old_name):
        frappe.rename_doc("User Metadata", old_name, new_name, 
                        force=True, show_alert=False)
        frappe.logger().info(f"Renamed User Metadata from {old_name} to {new_name}")
    
    # 3. Bulk update all Events records where user field matches old_name
    events = frappe.get_all("Events", filters={"user": old_name}, pluck="name")
    if events:
        # Bulk update using SQL for efficiency
        frappe.db.sql("""
            UPDATE `tabEvents`
            SET `user` = %s
            WHERE `user` = %s
        """, (new_name, old_name))
        frappe.logger().info(f"Updated {len(events)} Events records from {old_name} to {new_name}")

def on_user_update(doc, method):
	sync_organisation_manager_permission(doc.name)


def _normalize_org_name(organization):
	if organization is None:
		return ""
	return str(organization).strip()


def get_organisation_manager_allowed_orgs(user, org_id=None, metadata_doc=None):
	"""
	Organizations an Organisation Manager may access.

	Always includes primary User Metadata.org_id. Extra section orgs come from
	the allowed_organizations child table (Organisation Manager only).
	Ninja single-org membership is unchanged.
	"""
	if not user:
		return []

	primary = _normalize_org_name(org_id)
	extra = []

	if metadata_doc is not None:
		if not primary:
			primary = _normalize_org_name(metadata_doc.get("org_id"))
		for row in metadata_doc.get("allowed_organizations") or []:
			org = _normalize_org_name(row.get("organization"))
			if org:
				extra.append(org)
	else:
		if not primary:
			primary = _normalize_org_name(
				frappe.db.get_value("User Metadata", user, "org_id")
			)
		# Child rows live on the child table even when the parent field is a Custom Field.
		if frappe.db.exists("DocType", "Organisation Manager Organization"):
			extra = frappe.get_all(
				"Organisation Manager Organization",
				filters={"parent": user, "parenttype": "User Metadata"},
				pluck="organization",
				order_by="idx asc",
			)
			extra = [_normalize_org_name(org) for org in extra if _normalize_org_name(org)]

	allowed = []
	seen = set()
	for org in [primary, *extra]:
		if not org or org in seen:
			continue
		if not frappe.db.exists(USER_ORGANIZATION_DOCTYPE, org):
			continue
		seen.add(org)
		allowed.append(org)
	return allowed


def sync_organisation_manager_permission(user, org_id=None, metadata_doc=None):
	"""
	Keep User Permission (User Organization) in sync with Organisation Manager role.

	Organisation Managers may have multiple User Organization permissions (one per
	allowed section org). Other roles are unchanged; extras are removed when the
	role is absent.
	"""
	if not user or user in ("Administrator", "Guest"):
		return

	roles = set(frappe.get_roles(user))
	if SYSTEM_MANAGER_ROLE in roles:
		return

	has_role = ORGANISATION_MANAGER_ROLE in roles
	desired_orgs = (
		get_organisation_manager_allowed_orgs(
			user, org_id=org_id, metadata_doc=metadata_doc
		)
		if has_role
		else []
	)
	desired_set = set(desired_orgs)

	existing = frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": USER_ORGANIZATION_DOCTYPE},
		fields=["name", "for_value"],
	)

	existing_values = set()
	for perm in existing:
		if perm.for_value in desired_set:
			existing_values.add(perm.for_value)
		else:
			frappe.delete_doc("User Permission", perm.name, ignore_permissions=True)

	for org in desired_orgs:
		if org in existing_values:
			continue
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": user,
				"allow": USER_ORGANIZATION_DOCTYPE,
				"for_value": org,
				"apply_to_all_doctypes": 1,
			}
		).insert(ignore_permissions=True)


def create_solve_ninja(doc):
    if not frappe.db.exists("Ninja Profile", doc.name) and doc.name != "Administrator":
        in_import = frappe.flags.in_import
        frappe.get_doc({
            "doctype": "Ninja Profile",
            "user": doc.name,
            "acquisition_source_category": "Direct" if in_import else None
        }).insert(ignore_permissions=True)

def delete_user_with_related_records(user_email):
    """
    Delete a user and all related records (Login OTP, Events, Solve Event Participation, Ninja Profile, User Metadata).
    In production, only allows deletion if email is in approved list.
    
    Args:
        user_email (str): Email address of the user to delete
    """
    # Validate user email is provided
    if not user_email:
        frappe.throw("User email is required", frappe.ValidationError)
    
    # Check if running in production environment
    is_production = not frappe.conf.get("developer_mode", 0)
    
    # In production, validate against approved list
    if is_production:
        approved_list = frappe.conf.get("approved_user_deletion_list", [])
        if not approved_list:
            frappe.throw(
                "No approved user deletion list configured. Please add 'approved_user_deletion_list' to site_config.json",
                frappe.ValidationError
            )
        
        if user_email not in approved_list:
            frappe.throw(
                f"User '{user_email}' is not in the approved deletion list. "
                f"Only users in the approved list can be deleted in production environment.",
                frappe.ValidationError
            )
    
    # Get user by email
    user_name = frappe.db.get_value("User", {"email": user_email}, "name")
    
    if not user_name:
        frappe.throw(
            f"User with email '{user_email}' not found",
            frappe.DoesNotExistError
        )
    
    # Prevent deletion of Administrator
    if user_name == "Administrator":
        frappe.throw("Cannot delete Administrator user", frappe.ValidationError)
    
    # Delete Login OTP records if they exist
    frappe.db.delete("Login OTP", filters={"user": user_name})
    
    # Delete Events records if they exist
    frappe.db.delete("Events", filters={"user": user_name})

    # Delete Events Reviews records if they exist
    frappe.db.delete("Events Review", filters={"user": user_name})

    # Delete Solve Event Participation records if they exist
    frappe.db.delete("Solve Event Participation", filters={"user": user_name})

    from solve_ninja.doc_events.follow import delete_follows_for_user

    delete_follows_for_user(user_name)
    
    # Delete Ninja Profile if it exists
    if frappe.db.exists("Ninja Profile", user_name):
        frappe.delete_doc("Ninja Profile", user_name, ignore_permissions=True, force=True)
    
    # Delete User Metadata if it exists
    if frappe.db.exists("User Metadata", user_name):
        frappe.delete_doc("User Metadata", user_name, ignore_permissions=True, force=True)
    
    # Delete User (main record)
    frappe.delete_doc("User", user_name, ignore_permissions=True, force=True)
    frappe.db.commit()