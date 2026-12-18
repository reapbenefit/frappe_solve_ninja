// Copyright (c) 2026, ReapBenefit and contributors
// For license information, please see license.txt
/* eslint-disable */

frappe.query_reports["User Consent Report"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
		},
		{
			fieldname: "document_type",
			label: __("Document Type"),
			fieldtype: "Select",
			options: ["", "Adult", "Guardian", "Student"],
		},
		{
			fieldname: "document_version",
			label: __("Document Version"),
			fieldtype: "Data",
		},
		{
			fieldname: "channel",
			label: __("Channel"),
			fieldtype: "Select",
			options: ["", "web_app", "whatsapp_bot"],
		},
		{
			fieldname: "age_band_at_consent",
			label: __("Age Band"),
			fieldtype: "Select",
			options: ["", "18_plus", "under_18"],
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: ["", "Accepted", "Withdrawn"],
			default: "Accepted",
		},
	],
};
