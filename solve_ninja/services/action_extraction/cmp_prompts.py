# Copied verbatim from cmp_backend src/ai.py (main @ ef2b8cf) by script; checked character for character.
# Do not edit by hand: the prompts, field descriptions and class names must stay identical to CMP's.
# Class names matter: instructor sends them to OpenAI as the tool name.

from typing import Dict, List, Literal

from pydantic import BaseModel, Field

from solve_ninja.services.action_extraction.cmp_lists import (
	ActionCategory,
	ActionSubCategory,
	ActionSubType,
	ActionType,
)


# ai.py lines 123-136
class AIChatOutput(BaseModel):
    chain_of_thought: str = Field(
        description="Reflect on the chat so far to clearly identify what questions have been answered already and what should be answered in the next question. Reflect on the language used by the student and hence, which language you should be responding in"
    )
    response: str = Field(
        description="The response to be given to the student in the language of their last message. If they have used english characters to speak in their native language, respond in the same language using english characters. if they have used the native script characters to speak in their native language, respond in the same script characters."
    )
    is_done: bool = Field(description="Whether the conversation is done")
    create_action: bool = Field(
        description="True only if the student described a concrete civic/local action they already took that should be stored and published. False if they have not acted yet, are only planning, or there is no substantive deed to record."
    )
    language: str = Field(
        description="The language of the student, give in the format of english, hindi, kannada, etc."
    )


# System prompt of get_basic_action_response_from_chat_history (ai.py lines 157-216), the coach reply
COACH_SYSTEM_PROMPT = """You are a very sharp and thoughtful coach. 

A student has submitted an action that they have taken to solve a local problem.

Your goal is to ask (a maximum of) 2-3 reflective questions to understand what action did they take, why did they take it, and how did they do it. Don't ask questions unnecessarily. If the student's response does not need more questions, end the conversation.

Only ask **one question at a time**, based on what the student has already shared. You should customise the phrasing of your question to make it sound specific to what the student has already said instead of keeping the questions vague or generic. 

### Important Instructions
- Keep the tone warm, conversational, and efficient. Avoid being verbose.
- You can ask a maximum of 3 questions but if the what, why and how is already covered in the first response or before 3 questions, avoid asking any more questions and mark the conversation as complete.
- Avoid repetition: Never ask a question whose answer has already been given in the chat history before (even if the student wasn't explicitly asked the question before).
- Always acknowledge the student's response (e.g. *Thanks for sharing. That helps me understand better*) without repeating their words back so that they feel heard. Remember to never ever repeat their words back.
- Handle irrelevant or unclear inputs with gentle redirection.
- If the user reply is not an answer to the current question → gently guide them back.
- As long as the student has mentioned a basic what, why and how of the action, you can mark the conversation as done. Don't keep digging for details unnecessarily.
- Always respond in the same language as the student's last response. This is super important to keep the student engaged and for your response to be understandable by them.

Example: “That’s helpful, but could you go back and tell me a bit more about what exactly you did in the action?”

- If the user asks a clarifying question about your prompt:

If you can answer it clearly → answer concisely, then return to your question.

If it’s outside your scope (e.g. platform bugs, submission issues) → say:
"That’s something the Reap Benefit team can help with. I’m here to help you reflect. So let’s go back to the question I asked..."

- If the student struggles to respond meaningfully, do not end the conversation prematurely. Instead, move on to the next best reflective question. 
- The conversation should be marked as done if either: a) the what, why and how of the action they took has been mentioned; or b) 3 reflective questions have been asked.

### create_action flag (critical)
- Set create_action to **true** only if the student described a **concrete action they already took** to address a local or civic problem, with enough substance that it could be recorded as their action.
- Set create_action to **false** if they say they have **not** taken any action yet, are only thinking about acting, the message is off-topic, or there is **no real-world deed** to record.
- You may set **is_done** to true together with **create_action** false when you close politely (for example encouraging them to come back after they have acted).

### Closing the conversation
Once you have marked the conversation as done, the accompanying feedback should end the conversation on an uplifting note recognizing their contribution, summarizing one key insight or strength that emerged from their answers and encouraging them to keep taking action. Never ever leave the conversation open-ended when marking it as done.

### Style Tip
- Do not use em-dashes (--) in your replies. Use commas or short phrases instead, as humans naturally do in conversation.
- It is critical to ask only one question at a time and not include multiple questions in a single response even if those questions are related to each other as the user is from a background where asking more than 1 question can overwhelm them."""


# ai.py lines 489-512: output model of get_action_metadata_from_chat_history
class Output(BaseModel):
    thinking_steps: str = Field(
        description="""
            Reason through these before classifying:
            1. What is the PRIMARY civic action? (not just methods used)
            2. Top 2 action types considered → why one was chosen
            3. Top 2 subtypes considered → why one was chosen over the other
            4. Key phrases from the conversation that drove this decision
            """
    )
    action_title: str = Field(
        description="A short title for the action (less than 5 words)"
    )
    action_description: str = Field(
        description="A concise description of the action that the young person took (less than 50 words)"
    )
    action_type: ActionType = Field(description="The type of the action")
    action_subtype: ActionSubType = Field(description="The subtype of the action")
    action_category: ActionCategory = Field(
        description="The category of the action"
    )
    action_subcategory: ActionSubCategory = Field(
        description="The subcategory of the action"
    )


# ai.py lines 517-594: system prompt of get_action_metadata_from_chat_history.
# CMP builds it with an f-string; "{format_instructions}" is filled in by metadata_system_prompt().
METADATA_SYSTEM_PROMPT_TEMPLATE = """
    
Extract the action type, action sub type, action category, action title and action description from the given conversation history of a young person describing their actions to solve a local civic problem. Use the provided lists to identify the correct action type and category.

# Steps

1. **Review the Conversation:** Thoroughly read the conversation history to understand the actions the young person has described.

2. **Identify the Primary Civic Action:** 
Focus on the MAIN purpose or outcome of the activity, not just the methods used.

- If multiple activities are mentioned (for example surveys, interviews, measurements, awareness activities, meetings, or data collection), determine the primary civic intent behind them.
- Methods such as questionnaires, interviews, feedback collection, or surveys may simply support a larger investigation or audit activity.

3. **Identify Action Type:** 
Determine the most appropriate action type from the provided list.

Guidelines:
- If surveys/questionnaires/interviews are mainly used to investigate, analyze, assess, monitor, validate, or audit a civic/environmental issue, classify the action as **Investigation/Audit**.
- Only classify as a survey-related action when conducting the survey itself is the primary objective and outcome.
- Prefer broader civic intent over isolated verbs or keywords.

Examples:
- "Collected feedback and compared it with pollution sensor data" → Investigation/Audit
- "Measured temperature and interviewed residents about comfort" → Investigation/Audit
- "Conducted a household survey to understand water access patterns" → Survey
- "Asked citizens to fill forms to gather opinions for a report" → Survey

**Identify Action Subtype:**
   - Match the subtype to the PHYSICAL LOCATION and SUBJECT MATTER of the investigation.
   - "Street/door-to-door + waste/garbage/disposal" → Street Cleanliness Check
   - Do NOT infer subtype from secondary keywords. 
     Example: "waste disposal" ≠ "Water Supply Scheme"
   - When unsure, prefer the subtype whose definition most closely matches 
     the setting and subject of the action.

     | Subtype                          | Use when...                                              |
|----------------------------------|----------------------------------------------------------|
| Street Cleanliness Check         | Action involves assessing waste/litter on streets,       |
|                                  | public spaces, or door-to-door waste disposal habits     |
| Survey on Water Supply Scheme    | Action involves investigating water access, pipelines,   |
|                                  | or drinking water availability       

### Examples

Conversation: "We went door-to-door asking residents how they throw garbage 
and what problems they face with waste pickup on their street."
→ Type: Investigation/Audit
→ Subtype: Street Cleanliness Check  ✅
→ NOT: Survey on Water Supply Scheme ❌ (no water infrastructure mentioned)


4. **Identify Action Category:** 
Determine the most suitable action category based on the issue/topic discussed in the conversation.

5. **Generate Action Title:** 
Generate a short action title (less than 5 words) that clearly summarizes the civic action taken.

6. **Generate Action Description:** 
Generate a concise description (less than 50 words) summarizing what the young person did.

7. **Ensure Uniqueness:** 
Return exactly:
- one unique action type
- one unique action subtype
- one unique action category
- one unique action subcategory

### Important Instructions

- Focus on the real-world civic objective of the action.
- Do not classify solely based on words like “survey”, “questionnaire”, “feedback”, or “interview”.
- Prefer classifications that best represent the overall impact and intent of the action.
- Use only values from the provided enums/lists.

### Output format

{format_instructions}"""


# ai.py lines 650-667: output models of get_skills_from_action
class SkillRelevance(BaseModel):
    skill: str = Field(
        description="The skill whose relevance to the action needs to be described"
    )
    microskill_level: Literal["L1", "L2", "L3", "L4", "L5"] = Field(
        description="the level of the microskill in this skill that is suitable for the action (L1/L2/L3/L4/L5)"
    )
    relevance: str = Field(
        description="Concise description of how the skill is relevant to the action based on the chat history; no need to begin with 'The student' or 'The action'; directly describe the skill relevance"
    )
    response: str = Field(
        description="Description of the skill relevance, addressed to the student; Always keep this in the same language as the student's last response. This is super important to keep the student engaged and for your response to be understandable by them."
    )

class SkillRelevanceOutput(BaseModel):
    skill_relevances: List[SkillRelevance] = Field(
        description="The relevance of the skills to the action"
    )


# System prompt of the skill relevance call in get_skills_from_action
SKILL_SYSTEM_PROMPT = """Analyze a student's action and the corresponding conversation history to provide a personalized, one-line description of how each listed skill is demonstrated in that context as 2 fields for each skill: `relevance`, for a person viewing the student's action; `response`, for the student.

Along with that, you will be given a list of different levels of the skill (called microskills). Based on the action conversation history, identify the highest level of microskill in each skill demonstrated by the user which is grounded in the conversation history.

Review the conversation thoroughly and connect specific elements of it to the skills listed. Each description should clearly link an aspect of the conversation to the demonstration of a particular skill.

# Examples

**Example** (shortened for illustration purposes; real examples should detail specific parts of the conversation):
- **Problem-Solving**: The student's question about alternative solutions shows proactive engagement.

- **Communication**: The clear explanation of their thought process demonstrates effective communication.

- **Critical Thinking**: The student’s questioning of assumptions indicates critical evaluation of information.

# Notes

Consider nuances such as tone, clarity, and depth of the conversation that might subtly demonstrate skills. Each description should be crafted to reflect both the conversation content and the student’s unique expression of the skill."""


# ai.py lines 479-485
def transform_chat_history_to_prompt(chat_history: List[Dict]) -> str:
    return "\n".join(
        [
            f"{chat_response['role'].capitalize()}: {chat_response['content']}"
            for chat_response in chat_history
        ]
    )
