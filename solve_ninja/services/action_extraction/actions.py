"""Save an extracted action in Frappe: the Events record and one Energy Point Log per skill."""

import frappe

# Kept from CMP so reports and filters that use it keep working.
SOURCE = "ConversationalBot"


def create_action_event(event_id, user_email, metadata, skills, hours_invested):
	"""Insert the action the way api/events.py:create_events (POST) does for CMP.

	Same fields CMP sends (cmp_backend src/frappe.py:create_or_update_action_on_frappe), plus the
	hours, which CMP sets with a second request afterwards.
	"""
	doc = frappe.get_doc(
		{
			"doctype": "Events",
			"title": metadata["action_title"],
			"type": metadata["action_type"],
			"category": metadata["action_category"],
			"subcategory": metadata["action_subcategory"],
			"sub_type": metadata["action_subtype"],
			"user": user_email,
			"description": metadata["action_description"],
			"source": SOURCE,
			"hours_invested": hours_invested,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert(set_name=event_id)

	if skills and doc.user and frappe.db.exists("User", doc.user):
		for skill in skills:
			# CMP sends {"label": label, "summary": relevance, "level": microskill_level}.
			label = skill.get("label", "")
			summary = skill.get("relevance", "")
			level = skill.get("microskill_level")
			microskill = None
			if level and label:
				microskill = frappe.db.get_value("Microskill", {"level": level, "badge": label})

			energy_log = frappe.new_doc("Energy Point Log")
			energy_log.update(
				{
					"user": doc.user,
					"type": "Auto",
					"points": 100,
					"rule": label,
					"reason": summary,
					"reference_doctype": "Events",
					"reference_name": doc.name,
					"badge": label,
					"microskill": microskill,
					"reverted": 0,
					"seen": 0,
				}
			)
			energy_log.flags.ignore_permissions = True
			energy_log.insert()

	# As in create_events: after every badge is inserted, sent once the caller commits, and a queue
	# failure never stops the action from being saved.
	try:
		from solve_ninja.services.badge_lines import queue_badge_lines

		queue_badge_lines(doc.name)
	except Exception:
		frappe.log_error(frappe.get_traceback(), f"Badge lines queue failed for {doc.name}")

	return doc
