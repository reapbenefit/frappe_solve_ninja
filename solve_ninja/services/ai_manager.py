import asyncio
import os
from typing import Any, Dict, List, Optional, Type, TypedDict
import instructor
import backoff
from pathlib import Path
import frappe
from solve_ninja.models.ai import (
    BaseAIModel,
    MentorshipRequestModel,
    ActionRecordingModel,
)
from functools import lru_cache
from solve_ninja.models.chat_history import ChatHistory
import traceback
logger = frappe.logger("ai_manager", allow_site=True, file_count=10)


class UseCaseConfig(TypedDict):
    model: Type[BaseAIModel]
    max_done_signals: int
    system_prompt: str
    closure_message: str


@lru_cache(maxsize=None)
def _load_prompt(filename: str) -> str:
    prompt_path = Path(__file__).resolve().parent.parent / "prompts" / filename
    try:
        return prompt_path.read_text(encoding="utf-8")
    except Exception:
        logger.exception("Failed to load prompt: %s", prompt_path)
        return ""


MENTORSHIP_REQUEST_PROMPT = _load_prompt("mentorship_request.md")  # type: ignore

class AIManager:
    """Domain manager for AI chat responses."""

    USE_CASE_REGISTRY: Dict[str, UseCaseConfig] = {
        "Mentorship Request": {
            "model": MentorshipRequestModel,
            "max_done_signals": 2,
            "system_prompt": MENTORSHIP_REQUEST_PROMPT,
            "closure_message": "Thank you for your input. We'll be in touch soon.",
        },
        "Action Recording": {
            "model": ActionRecordingModel,
            "max_done_signals": 2,
            "system_prompt": "",
            "closure_message": "Thanks, we've recorded your action. Our team will be in touch soon.",
        },
    }
    DEFAULT_MODEL: str = "gpt-4.1-2025-04-14"
    MAX_OUTPUT_TOKENS: int = 8096
    TEMPERATURE: float = 0.1
    RESPONSE_MODEL: Type[BaseAIModel] = BaseAIModel
    MODE = instructor.Mode.RESPONSES_TOOLS
    MAX_DONE_SIGNALS = 2

    @classmethod
    def get_api_key(cls) -> Optional[str]:
        """Fetch at runtime to avoid frappe.conf access during RQ worker module import."""
        return frappe.conf.get("openai_api_key")

    @classmethod
    def get_use_cases(cls) -> List[str]:
        return list(cls.USE_CASE_REGISTRY.keys())

    @staticmethod
    def _response_to_dict(response: Any) -> Dict[str, Any]:
        if hasattr(response, "model_dump"):
            return response.model_dump()
        if hasattr(response, "dict"):
            return response.dict()
        return {}

    @staticmethod
    def _is_closure_prompt(text: str) -> bool:
        normalized = text.lower()
        return "anything else" in normalized and "wrap up" in normalized

    @staticmethod
    def use_case_fields_complete(ai_response: BaseAIModel) -> bool:
        response_type = type(ai_response)
        try:
            base_fields = set(BaseAIModel.model_fields.keys())
            response_fields = set(response_type.model_fields.keys())
        except Exception:
            return False

        use_case_fields = response_fields - base_fields
        if not use_case_fields:
            return True
        for field_name in use_case_fields:
            value = getattr(ai_response, field_name, None)
            if value is None:
                return False
            if isinstance(value, str) and not value.strip():
                return False
        return True

    @classmethod
    async def get_response(
        cls,
        list_chat_history: List[ChatHistory],
        use_case: str,
    ) -> BaseAIModel:
        try:
            if use_case not in cls.USE_CASE_REGISTRY:
                raise ValueError(f"Unknown use case for AI response: {use_case}")
            
            response_model = AIManager.USE_CASE_REGISTRY[use_case]["model"]

            system_prompt = AIManager.USE_CASE_REGISTRY[use_case]["system_prompt"]

            response = await run_llm_responses_with_instructor(
                input=[
                    {
                        "role": "system",
                        "content": system_prompt,
                    }
                ]
                + [
                    {
                        "role": msg.role,
                        "content": msg.user_message,
                    }
                    for msg in list_chat_history
                ],
                response_model=response_model,
            )

            response_dict = AIManager._response_to_dict(response)
            use_case_result = response_model.model_validate(response_dict)

            check_if_complete = cls.use_case_fields_complete(use_case_result)
            current_done_signal_count = list_chat_history[-1].done_signal_count

            if check_if_complete or current_done_signal_count > 0:
                use_case_result.done_signal_count = current_done_signal_count + 1

            if use_case_result.done_signal_count >= AIManager.USE_CASE_REGISTRY[use_case]["max_done_signals"]:
                use_case_result.response = AIManager.USE_CASE_REGISTRY[use_case]["closure_message"]
                use_case_result.is_done = True

            
            
            return use_case_result
        except Exception as e:
            frappe.log_error(
                title="AI Manager Error",
                message=traceback.format_exc()
            )
            raise e

def is_reasoning_model(model: str) -> bool:
    return model in [
        "o3-mini-2025-01-31",
        "o3-mini",
        "o1-preview-2024-09-12",
        "o1-preview",
        "o1-mini",
        "o1-mini-2024-09-12",
        "o1",
        "o1-2024-12-17",
    ]


def _sends_temperature(model: str) -> bool:
    """GPT-5 and reasoning models reject a fixed temperature."""
    if is_reasoning_model(model):
        return False
    return not (model or "").startswith("gpt-5")


def _token_counts(parsed) -> tuple[int | None, int | None]:
    raw = getattr(parsed, "_raw_response", None)
    usage = getattr(raw, "usage", None) if raw is not None else None
    if usage is None:
        return None, None
    input_tokens = getattr(usage, "input_tokens", None)
    if input_tokens is None:
        input_tokens = getattr(usage, "prompt_tokens", None)
    output_tokens = getattr(usage, "output_tokens", None)
    if output_tokens is None:
        output_tokens = getattr(usage, "completion_tokens", None)
    return input_tokens, output_tokens


def _log_token_counts(parsed, model_name: str, attempt: int) -> None:
    input_tokens, output_tokens = _token_counts(parsed)
    frappe.logger("badge_lines", allow_site=True).info(
        "model=%s attempt=%s input_tokens=%s output_tokens=%s",
        model_name,
        attempt,
        input_tokens,
        output_tokens,
    )


async def _run_llm_responses_once(
    input: List,
    response_model: Type[BaseAIModel],
    *,
    model_name: str,
    log_usage: bool,
    attempt: int,
    call_kwargs: dict,
):
    api_key = AIManager.get_api_key()
    if not api_key:
        raise ValueError("Missing OpenAI API key. Set `openai_api_key` in your site config.")
    os.environ["OPENAI_API_KEY"] = api_key

    client = instructor.from_provider(
        model=f"openai/{model_name}",
        mode=AIManager.MODE,
        async_client=True,
    )

    model_kwargs = {}
    if _sends_temperature(model_name):
        model_kwargs["temperature"] = 0
    model_kwargs.update(call_kwargs)

    parsed = await client.responses.create(
        input=input,
        max_output_tokens=AIManager.MAX_OUTPUT_TOKENS,
        response_model=response_model,
        store=True,
        **model_kwargs,
    )
    if log_usage:
        _log_token_counts(parsed, model_name, attempt)
    return parsed


async def run_llm_responses_with_instructor(
    input: List,
    response_model: Type[BaseAIModel],
    **kwargs,
):
    """Call the model. max_tries defaults to 5 so existing callers keep their retries."""
    max_tries = int(kwargs.pop("max_tries", 5) or 5)
    log_usage = bool(kwargs.pop("log_usage", False))
    model_name = kwargs.pop("model", None) or AIManager.DEFAULT_MODEL
    attempt = {"n": 0}

    @backoff.on_exception(backoff.expo, Exception, max_tries=max_tries, factor=2)
    async def _attempt():
        attempt["n"] += 1
        return await _run_llm_responses_once(
            input,
            response_model,
            model_name=model_name,
            log_usage=log_usage,
            attempt=attempt["n"],
            call_kwargs=kwargs,
        )

    return await _attempt()


