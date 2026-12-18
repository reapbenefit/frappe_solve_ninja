# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.query_builder.functions import Count, Max, Min
from frappe.utils import get_datetime


def execute(filters=None):
	filters = frappe._dict(filters or {})
	columns = get_columns()
	data = get_data(filters)
	return columns, data


def get_columns():
	return [
		{
			"label": _("Document Type"),
			"fieldname": "document_type",
			"fieldtype": "Data",
			"width": 130,
		},
		{
			"label": _("Document Version"),
			"fieldname": "document_version",
			"fieldtype": "Data",
			"width": 140,
		},
		{
			"label": _("Channel"),
			"fieldname": "channel",
			"fieldtype": "Data",
			"width": 130,
		},
		{
			"label": _("Age Band"),
			"fieldname": "age_band_at_consent",
			"fieldtype": "Data",
			"width": 120,
		},
		{
			"label": _("Status"),
			"fieldname": "status",
			"fieldtype": "Data",
			"width": 110,
		},
		{
			"label": _("Consent Records"),
			"fieldname": "consent_count",
			"fieldtype": "Int",
			"width": 140,
		},
		{
			"label": _("Unique Users"),
			"fieldname": "unique_users",
			"fieldtype": "Int",
			"width": 130,
		},
		{
			"label": _("First Consented At"),
			"fieldname": "first_consented_at",
			"fieldtype": "Datetime",
			"width": 165,
		},
		{
			"label": _("Last Consented At"),
			"fieldname": "last_consented_at",
			"fieldtype": "Datetime",
			"width": 165,
		},
	]


def get_data(filters):
	if not frappe.db.exists("DocType", "User Consent") or not frappe.db.table_exists("User Consent"):
		return []

	uc = DocType("User Consent")
	query = (
		frappe.qb.from_(uc)
		.select(
			uc.document_type.as_("document_type"),
			uc.document_version.as_("document_version"),
			uc.channel.as_("channel"),
			uc.age_band_at_consent.as_("age_band_at_consent"),
			uc.status.as_("status"),
			Count(uc.name).as_("consent_count"),
			Count(uc.user).distinct().as_("unique_users"),
			Min(uc.consented_at).as_("first_consented_at"),
			Max(uc.consented_at).as_("last_consented_at"),
		)
		.groupby(
			uc.document_type,
			uc.document_version,
			uc.channel,
			uc.age_band_at_consent,
			uc.status,
		)
		.orderby(uc.document_type)
		.orderby(uc.document_version)
		.orderby(uc.channel)
		.orderby(uc.age_band_at_consent)
	)

	if filters.get("from_date"):
		query = query.where(uc.consented_at >= get_datetime(f"{filters.get('from_date')} 00:00:00"))
	if filters.get("to_date"):
		query = query.where(uc.consented_at <= get_datetime(f"{filters.get('to_date')} 23:59:59"))
	if filters.get("document_type"):
		query = query.where(uc.document_type == filters.get("document_type"))
	if filters.get("document_version"):
		query = query.where(uc.document_version == filters.get("document_version"))
	if filters.get("channel"):
		query = query.where(uc.channel == filters.get("channel"))
	if filters.get("age_band_at_consent"):
		query = query.where(uc.age_band_at_consent == filters.get("age_band_at_consent"))
	if filters.get("status"):
		query = query.where(uc.status == filters.get("status"))

	return query.run(as_dict=True)
