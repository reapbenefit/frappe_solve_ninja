"""Read-only checks to run on a site before switching on "Use Frappe for action extraction".

    bench --site <site> execute solve_ninja.services.action_extraction.checks.check_lists
    bench --site <site> execute solve_ninja.services.action_extraction.checks.compare_with_cmp \
        --kwargs "{'limit': 20}"

Neither writes to the database. compare_with_cmp calls OpenAI (2-3 requests per action and mode).
"""

import json

import frappe

from solve_ninja.services.action_extraction.cmp_lists import (
	ActionCategory,
	ActionSubCategory,
	ActionSubType,
	ActionType,
)
from solve_ninja.services.action_extraction.cmp_skills import (
	extract_skill_from_action_type,
	skill_to_microskills,
	skill_to_name,
)


def _names(doctype, filters=None):
	return set(frappe.get_all(doctype, filters=filters or {}, pluck="name"))


def check_lists():
	"""Every value the AI can pick must exist in Frappe, or saving the action fails.

	Checks the CMP types, subtypes, categories, subcategories, skill labels and microskill levels
	(copied into cmp_lists.py and cmp_skills.py) against Event Type, Event Category,
	Event Sub Category, Energy Point Rule and Microskill.
	"""
	problems = []

	def missing(label, values, existing):
		absent = sorted(v for v in values if v not in existing)
		for value in absent:
			problems.append(f"{label}: '{value}' not found")
		return absent

	missing("Action type (Event Type, group)", [t.value for t in ActionType], _names("Event Type", {"is_group": 1}))
	missing("Action subtype (Event Type, not group)", [t.value for t in ActionSubType], _names("Event Type", {"is_group": 0}))
	missing("Action category (Event Category)", [c.value for c in ActionCategory], _names("Event Category"))
	missing("Action subcategory (Event Sub Category)", [c.value for c in ActionSubCategory], _names("Event Sub Category"))

	# Energy Point Log.rule and .badge are set to the skill label.
	missing("Skill label (Energy Point Rule)", skill_to_name.values(), _names("Energy Point Rule"))
	for name, label in skill_to_name.items():
		for microskill in skill_to_microskills.get(name, []):
			if not frappe.db.exists("Microskill", {"badge": label, "level": microskill["level"]}):
				problems.append(f"Microskill: '{label}' level {microskill['level']} not found (log saved without a microskill)")

	for subtype in ActionSubType:
		unknown = [s for s in extract_skill_from_action_type(subtype) if s not in skill_to_name]
		if unknown:
			problems.append(f"Subtype '{subtype.value}' maps to unknown skills {unknown}")

	source = frappe.get_meta("Events").get_field("source")
	if source and source.fieldtype == "Select" and "ConversationalBot" not in (source.options or "").split("\n"):
		problems.append("Events.source has no 'ConversationalBot' option")

	print("OK: every CMP value exists in Frappe." if not problems else f"{len(problems)} problem(s):")
	for problem in problems:
		print(" -", problem)
	return {"ok": not problems, "problems": problems}


def _cmp_result(event_id):
	event = frappe.db.get_value(
		"Events", event_id, ["title", "type", "sub_type", "category", "subcategory"], as_dict=True
	)
	if not event:
		return None
	event["skills"] = sorted(
		frappe.get_all(
			"Energy Point Log",
			filters={"reference_doctype": "Events", "reference_name": event_id},
			pluck="badge",
		)
	)
	return event


def _frappe_result(extraction):
	return {
		"title": extraction["action_title"],
		"type": extraction["action_type"],
		"sub_type": extraction["action_subtype"],
		"category": extraction["action_category"],
		"subcategory": extraction["action_subcategory"],
		"skills": sorted(s["label"] for s in extraction.get("skills") or []),
	}


def compare_with_cmp(limit=20, submissions=None, modes=("message_only", "with_coach_reply")):
	"""Run past single-message actions through Frappe's extraction and compare with what CMP saved.

	Reads Action Submissions that CMP processed (status Done, with an action) and their Events and
	Energy Point Logs. Saves nothing. The AI is not fully deterministic, so a few differences are
	expected; look at subtype and skills first.

	submissions: optional list of Action Submission names; otherwise the latest `limit`.
	modes: "message_only" (the default setting) and/or "with_coach_reply".
	"""
	from solve_ninja.api.single_message_action import _extract_in_frappe

	if isinstance(submissions, str):
		submissions = json.loads(submissions)
	if isinstance(modes, str):
		modes = [modes]
	filters = {"status": "Done", "event_id": ("is", "set"), "extraction_engine": ("!=", "Frappe")}
	if submissions:
		filters["name"] = ("in", submissions)
	rows = frappe.get_all(
		"Action Submission",
		filters=filters,
		fields=["name", "raw_text", "event_id"],
		order_by="creation desc",
		limit=None if submissions else int(limit),
	)

	fields = ("type", "sub_type", "category", "subcategory", "skills")
	totals = {mode: {"compared": 0, "same": dict.fromkeys(fields, 0)} for mode in modes}
	report = []
	for row in rows:
		cmp = _cmp_result(row.event_id)
		if not cmp:
			continue
		entry = {"submission": row.name, "text": row.raw_text, "cmp": cmp}
		for mode in modes:
			try:
				ours = _frappe_result(_extract_in_frappe(row, include_coach_reply=mode == "with_coach_reply"))
			except Exception as e:
				entry[mode] = {"error": repr(e)}
				continue
			totals[mode]["compared"] += 1
			diff = {}
			for field in fields:
				if ours[field] == cmp[field]:
					totals[mode]["same"][field] += 1
				else:
					diff[field] = {"cmp": cmp[field], "frappe": ours[field]}
			entry[mode] = {"result": ours, "differences": diff}
		report.append(entry)

		print(f"\n{row.name}: {row.raw_text[:100]!r}")
		for mode in modes:
			result = entry.get(mode, {})
			if "error" in result:
				print(f"  {mode}: ERROR {result['error']}")
			elif not result.get("differences"):
				print(f"  {mode}: same")
			else:
				for field, d in result["differences"].items():
					print(f"  {mode}: {field}: CMP={d['cmp']!r} Frappe={d['frappe']!r}")

	print("\nSummary (same as CMP / compared):")
	for mode, total in totals.items():
		parts = ", ".join(f"{f} {n}/{total['compared']}" for f, n in total["same"].items())
		print(f"  {mode}: {parts}")

	# Nothing should have been written; make sure of it.
	frappe.db.rollback()
	return {"totals": totals, "report": report}
