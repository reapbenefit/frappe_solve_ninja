# Copyright (c) 2026, ReapBenefit and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from solve_ninja.api.v1.ninja_query_utils import (
	normalize_organizations_filter,
	resolve_organization_filters,
	selected_organizations_from_filters,
)
from solve_ninja.doc_events.user import (
	ORGANISATION_MANAGER_ROLE,
	get_organisation_manager_allowed_orgs,
	sync_organisation_manager_permission,
)


class TestOrganisationManagerMultiOrg(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.org_a = self._ensure_org("OM Multi Org A")
		self.org_b = self._ensure_org("OM Multi Org B")
		self.org_c = self._ensure_org("OM Multi Org C")
		self.manager = self._ensure_manager_user(
			email="om.multi.org@example.com",
			primary_org=self.org_a,
			extra_orgs=[self.org_b, self.org_c],
		)

	def tearDown(self):
		frappe.set_user("Administrator")
		if frappe.db.exists("User", self.manager):
			frappe.delete_doc("User", self.manager, force=True, ignore_permissions=True)
		for org in (self.org_a, self.org_b, self.org_c):
			if frappe.db.exists("User Organization", org):
				frappe.delete_doc("User Organization", org, force=True, ignore_permissions=True)
		super().tearDown()

	def _ensure_org(self, name):
		if not frappe.db.exists("User Organization", name):
			doc = frappe.get_doc(
				{
					"doctype": "User Organization",
					"org_name": name,
				}
			)
			doc.insert(ignore_permissions=True)
			if frappe.db.has_column("User Organization", "org_id"):
				frappe.db.set_value(
					"User Organization", doc.name, "org_id", doc.name, update_modified=False
				)
			return doc.name
		return name

	def _ensure_manager_user(self, email, primary_org, extra_orgs=None):
		if frappe.db.exists("User", email):
			frappe.delete_doc("User", email, force=True, ignore_permissions=True)

		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "OM Multi",
				"send_welcome_email": 0,
				"roles": [{"role": ORGANISATION_MANAGER_ROLE}],
			}
		).insert(ignore_permissions=True)

		meta_kwargs = {
			"doctype": "User Metadata",
			"user": user.name,
			"org_id": primary_org,
		}
		if frappe.db.exists("DocType", "Organisation Manager Organization"):
			meta_kwargs["allowed_organizations"] = [
				{"organization": org} for org in (extra_orgs or [])
			]

		if frappe.db.exists("User Metadata", user.name):
			meta = frappe.get_doc("User Metadata", user.name)
			meta.org_id = primary_org
			if "allowed_organizations" in meta_kwargs:
				meta.set("allowed_organizations", meta_kwargs["allowed_organizations"])
			meta.save(ignore_permissions=True)
		else:
			try:
				frappe.get_doc(meta_kwargs).insert(ignore_permissions=True)
			except Exception:
				# Custom field may not exist yet in some test bootstraps.
				frappe.get_doc(
					{
						"doctype": "User Metadata",
						"user": user.name,
						"org_id": primary_org,
					}
				).insert(ignore_permissions=True)

		sync_organisation_manager_permission(user.name)
		return user.name

	def test_normalize_organizations_filter_accepts_list_and_single(self):
		self.assertEqual(
			normalize_organizations_filter(
				{"organization": "A", "organizations": ["B", "A", "C"]}
			),
			["A", "B", "C"],
		)
		self.assertEqual(
			normalize_organizations_filter({"organizations": "A, B"}),
			["A", "B"],
		)

	def test_allowed_orgs_include_primary_and_extras(self):
		allowed = get_organisation_manager_allowed_orgs(self.manager)
		self.assertEqual(allowed[0], self.org_a)
		self.assertIn(self.org_b, allowed)
		self.assertIn(self.org_c, allowed)

	def test_sync_creates_user_permissions_for_all_allowed_orgs(self):
		perms = frappe.get_all(
			"User Permission",
			filters={"user": self.manager, "allow": "User Organization"},
			pluck="for_value",
		)
		self.assertCountEqual(perms, [self.org_a, self.org_b, self.org_c])

	def test_resolve_defaults_to_all_allowed_for_manager(self):
		frappe.set_user(self.manager)
		filters = resolve_organization_filters({}, require_organization=True)
		self.assertCountEqual(
			filters.get("organizations"),
			[self.org_a, self.org_b, self.org_c],
		)
		self.assertIsNone(filters.get("organization"))

	def test_resolve_rejects_org_outside_allowed_set(self):
		frappe.set_user(self.manager)
		with self.assertRaises(frappe.PermissionError):
			resolve_organization_filters(
				{"organization": "Someone Else Org"},
				require_organization=True,
			)

	def test_resolve_allows_subset_of_allowed_orgs(self):
		frappe.set_user(self.manager)
		filters = resolve_organization_filters(
			{"organizations": [self.org_a, self.org_c]},
			require_organization=True,
		)
		self.assertEqual(filters.get("organizations"), [self.org_a, self.org_c])
		self.assertEqual(
			selected_organizations_from_filters(filters),
			[self.org_a, self.org_c],
		)
