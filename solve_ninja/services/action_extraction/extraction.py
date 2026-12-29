"""Action classification and skills, run inside Frappe instead of CMP.

Uses CMP's exact model, prompts, output models and lists (see cmp_prompts.py, cmp_lists.py and
cmp_skills.py) and calls OpenAI the same way CMP does (cmp_backend src/ai.py and src/llm.py).
CMP's Phoenix tracing is not copied: the outputs are stored on the Action Submission instead.
"""

import json

import backoff
import frappe
import instructor
from openai import OpenAI

from solve_ninja.services.action_extraction.cmp_prompts import (
	COACH_SYSTEM_PROMPT,
	METADATA_SYSTEM_PROMPT_TEMPLATE,
	SKILL_SYSTEM_PROMPT,
	AIChatOutput,
	Output,
	SkillRelevanceOutput,
	transform_chat_history_to_prompt,
)
from solve_ninja.services.action_extraction.cmp_skills import (
	extract_skill_from_action_type,
	skill_to_microskills,
	skill_to_name,
)

# CMP uses this model for all three calls.
MODEL = "gpt-4.1-2025-04-14"
MAX_OUTPUT_TOKENS = 8096
# CMP's coach call overrides its default temperature of 0 with 0.1.
COACH_TEMPERATURE = 0.1

# Copied from langchain_core 0.3.40 (output_parsers/pydantic.py), the version CMP pins. CMP's
# PydanticOutputParser.get_format_instructions() builds the "{format_instructions}" part of the
# classification prompt with it. Copied so Frappe needs no LangChain dependency.
_PYDANTIC_FORMAT_INSTRUCTIONS = """The output should be formatted as a JSON instance that conforms to the JSON schema below.

As an example, for the schema {{"properties": {{"foo": {{"title": "Foo", "description": "a list of strings", "type": "array", "items": {{"type": "string"}}}}}}, "required": ["foo"]}}
the object {{"foo": ["bar", "baz"]}} is a well-formatted instance of the schema. The object {{"properties": {{"foo": ["bar", "baz"]}}}} is not well-formatted.

Here is the output schema:
```
{schema}
```"""


def format_instructions(pydantic_object) -> str:
	"""Same text as langchain_core 0.3.40 PydanticOutputParser.get_format_instructions()."""
	schema = dict(pydantic_object.model_json_schema().items())
	reduced_schema = schema
	if "title" in reduced_schema:
		del reduced_schema["title"]
	if "type" in reduced_schema:
		del reduced_schema["type"]
	schema_str = json.dumps(reduced_schema, ensure_ascii=False)
	return _PYDANTIC_FORMAT_INSTRUCTIONS.format(schema=schema_str)


def metadata_system_prompt() -> str:
	return METADATA_SYSTEM_PROMPT_TEMPLATE.replace("{format_instructions}", format_instructions(Output))


def _api_key():
	api_key = frappe.conf.get("openai_api_key")
	if not api_key:
		raise ValueError("Missing OpenAI API key. Set `openai_api_key` in your site config.")
	return api_key


# CMP's run_llm_responses_with_instructor / stream_llm_responses_with_instructor (src/llm.py):
# instructor.from_provider("openai/<model>", mode=RESPONSES_TOOLS), which is from_openai(OpenAI(), model=..., mode=...),
# retried with the same backoff.
def _instructor_client():
	return instructor.from_openai(OpenAI(api_key=_api_key()), model=MODEL, mode=instructor.Mode.RESPONSES_TOOLS)


@backoff.on_exception(backoff.expo, Exception, max_tries=5, factor=2)
def _instructor_create(input, response_model, temperature):
	return _instructor_client().responses.create(
		input=input,
		response_model=response_model,
		max_output_tokens=MAX_OUTPUT_TOKENS,
		store=True,
		temperature=temperature,
	)


@backoff.on_exception(backoff.expo, Exception, max_tries=5, factor=2)
def get_coach_reply(chat_history):
	"""CMP get_basic_action_response_from_chat_history.

	CMP streams this call with create_partial, which makes instructor send OpenAI a different tool
	(PartialAIChatOutput), and CMP keeps the last partial. Streamed the same way here so the
	request is identical; the last partial is the complete reply.
	"""
	reply = None
	for reply in _instructor_client().responses.create_partial(
		input=[{"role": "system", "content": COACH_SYSTEM_PROMPT}] + chat_history,
		response_model=AIChatOutput,
		stream=True,
		max_output_tokens=MAX_OUTPUT_TOKENS,
		store=True,
		temperature=COACH_TEMPERATURE,
	):
		pass
	return reply


def get_action_metadata(chat_history):
	"""CMP get_action_metadata_from_chat_history."""
	response = _instructor_create(
		[
			{"role": "system", "content": metadata_system_prompt()},
			{"role": "user", "content": transform_chat_history_to_prompt(chat_history)},
		],
		Output,
		0,
	)
	return {
		"thinking_steps": response.thinking_steps,
		"action_title": response.action_title,
		"action_description": response.action_description,
		"action_type": response.action_type,
		"action_category": response.action_category,
		"action_subcategory": response.action_subcategory,
		"action_subtype": response.action_subtype,
	}


def skills_data_from_names(skill_names):
	"""What CMP's get_skills_data_from_names (src/db.py) returns.

	CMP seeds its skills table from skill_to_name, in that order (ids 1-10), and selects the rows
	without ORDER BY, so they come back in seed order.
	"""
	return [
		{"id": index, "name": name, "label": label, "microskills": skill_to_microskills[name]}
		for index, (name, label) in enumerate(skill_to_name.items(), start=1)
		if name in skill_names
	]


def get_skills(chat_history, action_subtype):
	"""CMP get_skills_from_action. Returns the skills with relevance, response and microskill_level."""
	skills = skills_data_from_names(extract_skill_from_action_type(action_subtype))
	skills_as_prompt = [{"name": skill["name"], "microskills": skill["microskills"]} for skill in skills]
	chat_history_prompt = transform_chat_history_to_prompt(chat_history)

	response = OpenAI(api_key=_api_key()).responses.parse(
		model=MODEL,
		input=[
			{"role": "system", "content": [{"type": "input_text", "text": SKILL_SYSTEM_PROMPT}]},
			{
				"role": "user",
				"content": [
					{
						"type": "input_text",
						"text": f"Conversation history:\n```\n{chat_history_prompt}\n```\nSkills:\n```\n{skills_as_prompt}\n```",
					}
				],
			},
		],
		temperature=0,
		text_format=SkillRelevanceOutput,
		store=True,
		max_output_tokens=MAX_OUTPUT_TOKENS,
	)

	skill_to_index = {skill["name"]: index for index, skill in enumerate(skills)}
	for skill_relevance in response.output_parsed.skill_relevances:
		# CMP raises a KeyError on a skill name it did not offer; skip it instead.
		index = skill_to_index.get(skill_relevance.skill)
		if index is None:
			continue
		skills[index]["relevance"] = skill_relevance.relevance
		skills[index]["response"] = skill_relevance.response
		skills[index]["microskill_level"] = skill_relevance.microskill_level

	return skills


def run_extraction(chat_history):
	"""Classification, then skills for the chosen subtype. Plain values, ready to store as JSON."""
	metadata = get_action_metadata(chat_history)
	skills = get_skills(chat_history, metadata["action_subtype"])
	for key in ("action_type", "action_category", "action_subcategory", "action_subtype"):
		metadata[key] = metadata[key].value
	metadata["skills"] = skills
	return metadata
