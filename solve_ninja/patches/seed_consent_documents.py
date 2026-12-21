import frappe
from frappe.utils import now_datetime


SEED_CONSENT_DOCUMENTS = (
	{
		"document_type": "Adult",
		"version": "v1",
		"title": "Solve Ninja Adult Consent & Privacy Terms (v1)",
		"language": "en",
		"content": (
			"<p><strong>[PLACEHOLDER v1 COPY — Pending Legal Approval]</strong></p>"
			"<p>By continuing as an adult participant (18+), you confirm that you have read and "
			"accept the Solve Ninja Terms of Use and Privacy Policy, and consent to Reap Benefit "
			"collecting and processing your profile, civic action submissions, and program "
			"participation records across Solve Ninja Web and WhatsApp channels.</p>"
		),
	},
	{
		"document_type": "Guardian",
		"version": "v1",
		"title": "Solve Ninja Parent / Guardian Consent (v1)",
		"language": "en",
		"content": (
			"<p><strong>[PLACEHOLDER v1 COPY — Pending Legal Approval]</strong></p>"
			"<p>As the parent or legal guardian of a participant under 18 years of age, you "
			"consent to your child/ward participating in Solve Ninja programs and to Reap Benefit "
			"collecting and processing their profile and civic action data in accordance with "
			"applicable child safety and privacy policies.</p>"
		),
	},
	{
		"document_type": "Student",
		"version": "v1",
		"title": "Solve Ninja Student Assent & Participation Terms (v1)",
		"language": "en",
		"content": (
			"<p><strong>[PLACEHOLDER v1 COPY — Pending Legal Approval]</strong></p>"
			"<p>I confirm that I have my parent or guardian's permission to participate in Solve Ninja, "
			"and I agree to follow the Solve Ninja Community Guidelines and Terms of Use while "
			"recording actions and engaging on Solve Ninja Web and WhatsApp.</p>"
		),
	},
)


def execute():
	"""Seed initial active v1 Consent Document records idempotently."""
	if not frappe.db.exists("DocType", "Consent Document"):
		return

	effective_from = now_datetime()
	for spec in SEED_CONSENT_DOCUMENTS:
		doc_type = spec["document_type"]
		if frappe.db.exists("Consent Document", {"document_type": doc_type, "is_active": 1}):
			continue
		if frappe.db.exists("Consent Document", {"document_type": doc_type, "version": spec["version"]}):
			continue

		doc = frappe.get_doc(
			{
				"doctype": "Consent Document",
				"document_type": doc_type,
				"version": spec["version"],
				"title": spec["title"],
				"effective_from": effective_from,
				"is_active": 1,
				"language": spec["language"],
				"content": spec["content"],
			}
		)
		doc.insert(ignore_permissions=True)
