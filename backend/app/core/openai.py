import json
import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from app.core.settings import Settings

logger = logging.getLogger(__name__)


class OpenAIStructuredOutputError(RuntimeError):
    def __init__(self, code: str, safe_message: str, *, retryable: bool) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message
        self.retryable = retryable


def create_openai_client(
    settings: Settings,
    *,
    timeout_seconds: float | None = None,
    max_retries: int | None = None,
) -> AsyncOpenAI:
    if not settings.openai_api_key:
        raise OpenAIStructuredOutputError(
            "openai_not_configured",
            "OpenAI is not configured",
            retryable=False,
        )
    return AsyncOpenAI(
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        timeout=timeout_seconds or settings.openai_timeout_seconds,
        max_retries=settings.openai_max_retries if max_retries is None else max_retries,
    )


def require_parsed_output[StructuredOutput: BaseModel](
    response: Any,
    expected_type: type[StructuredOutput],
    *,
    code_prefix: str,
) -> StructuredOutput:
    status = getattr(response, "status", None)
    if status != "completed":
        raise OpenAIStructuredOutputError(
            f"{code_prefix}_incomplete",
            "OpenAI did not complete the structured response",
            retryable=status in {"queued", "in_progress", "incomplete", "failed"},
        )
    parsed = getattr(response, "output_parsed", None)
    if parsed is None:
        raise OpenAIStructuredOutputError(
            f"{code_prefix}_refused_or_empty",
            "OpenAI returned no usable structured response",
            retryable=False,
        )
    if isinstance(parsed, expected_type):
        return parsed
    return expected_type.model_validate(parsed)


def _structured_api_mode(settings: Settings) -> str:
    if settings.openai_api_mode != "auto":
        return settings.openai_api_mode
    hostname = (urlparse(settings.openai_base_url).hostname or "").casefold()
    return "responses" if hostname == "api.openai.com" else "chat_completions"


def _uses_official_openai(settings: Settings) -> bool:
    hostname = (urlparse(settings.openai_base_url).hostname or "").casefold()
    return hostname == "api.openai.com"


def _guided_json_instructions[StructuredOutput: BaseModel](
    instructions: str,
    output_type: type[StructuredOutput],
) -> str:
    schema = json.dumps(output_type.model_json_schema(), ensure_ascii=True)
    return (
        f"{instructions.rstrip()}\n\n"
        "Return exactly one JSON object. It must validate against this JSON Schema. "
        "Do not add markdown fences, commentary, or fields outside the schema.\n"
        f"<json_schema>{schema}</json_schema>"
    )


def _content_as_text(content: object) -> str | None:
    if isinstance(content, str):
        return content.strip() or None
    if not isinstance(content, list):
        return None

    parts: list[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
            continue
        if isinstance(part, dict):
            value = part.get("text") or part.get("content")
        else:
            value = getattr(part, "text", None) or getattr(part, "content", None)
        if isinstance(value, str):
            parts.append(value)
    text = "".join(parts).strip()
    return text or None


def _decode_json_content(content: str) -> object:
    value = content.strip()
    if value.startswith("```"):
        _, _, value = value.partition("\n")
        value = value.rsplit("```", 1)[0].strip()
    start = value.find("{")
    if start < 0:
        raise ValueError("Structured response did not contain a JSON object")
    payload, _ = json.JSONDecoder().raw_decode(value[start:])
    return payload


async def parse_structured_output[StructuredOutput: BaseModel](
    client: AsyncOpenAI,
    settings: Settings,
    *,
    model: str,
    instructions: str,
    input_text: str,
    output_type: type[StructuredOutput],
    max_output_tokens: int,
    code_prefix: str,
    gateway_json_contract: str | None = None,
    output_normalizer: Callable[[object], object] | None = None,
    gateway_extra_body: dict[str, object] | None = None,
) -> StructuredOutput:
    mode = _structured_api_mode(settings)
    completion: Any
    try:
        if mode == "responses" and _uses_official_openai(settings):
            response = await client.responses.parse(
                model=model,
                instructions=instructions,
                input=input_text,
                text_format=output_type,
                reasoning={"effort": settings.openai_reasoning_effort},
                max_output_tokens=max_output_tokens,
                store=False,
            )
            return require_parsed_output(
                response,
                output_type,
                code_prefix=code_prefix,
            )

        if _uses_official_openai(settings):
            completion = await client.chat.completions.parse(
                model=model,
                messages=[
                    {"role": "system", "content": instructions},
                    {"role": "user", "content": input_text},
                ],
                response_format=output_type,
                max_completion_tokens=max_output_tokens,
            )
        else:
            system_content = (
                f"{instructions.rstrip()}\n\n{gateway_json_contract.strip()}"
                if gateway_json_contract
                else _guided_json_instructions(instructions, output_type)
            )
            completion = await client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": system_content,
                    },
                    {"role": "user", "content": input_text},
                ],
                response_format={"type": "json_object"},
                max_completion_tokens=max_output_tokens,
                extra_body=gateway_extra_body,
            )
    except (AttributeError, TypeError) as exc:
        raise OpenAIStructuredOutputError(
            f"{code_prefix}_malformed_response",
            "The configured OpenAI-compatible provider returned an invalid structured response",
            retryable=True,
        ) from exc

    try:
        choices = getattr(completion, "choices", None)
        if not choices:
            raise ValueError("Completion did not contain a choice")
        message = choices[0].message
        if not _uses_official_openai(settings):
            raw_content = getattr(message, "content", None)
            content = _content_as_text(raw_content)
            if content is None:
                reasoning_content = _content_as_text(
                    getattr(message, "reasoning_content", None)
                )
                logger.warning(
                    "openai_compatible_empty_structured_response "
                    "model=%s code_prefix=%s finish_reason=%s content_type=%s "
                    "content_length=%s has_reasoning_content=%s "
                    "reasoning_content_length=%s has_refusal=%s",
                    model,
                    code_prefix,
                    getattr(choices[0], "finish_reason", None),
                    type(raw_content).__name__,
                    len(raw_content) if isinstance(raw_content, str) else 0,
                    reasoning_content is not None,
                    len(reasoning_content) if reasoning_content else 0,
                    bool(getattr(message, "refusal", None)),
                )
                raise OpenAIStructuredOutputError(
                    f"{code_prefix}_refused_or_empty",
                    "The configured model returned no usable structured response",
                    retryable=True,
                )
            payload = _decode_json_content(content)
            if output_normalizer is not None:
                payload = output_normalizer(payload)
            return output_type.model_validate(payload)
        parsed = getattr(message, "parsed", None)
        if parsed is None:
            refusal = getattr(message, "refusal", None)
            raise OpenAIStructuredOutputError(
                f"{code_prefix}_refused_or_empty",
                "The configured model returned no usable structured response",
                retryable=not bool(refusal),
            )
        if isinstance(parsed, output_type):
            return parsed
        return output_type.model_validate(parsed)
    except OpenAIStructuredOutputError:
        raise
    except (json.JSONDecodeError, ValidationError, ValueError, TypeError, AttributeError) as exc:
        raise OpenAIStructuredOutputError(
            f"{code_prefix}_malformed_response",
            "The configured OpenAI-compatible provider returned an invalid structured response",
            retryable=True,
        ) from exc


def classify_openai_error(
    error: openai.APIError,
    *,
    code_prefix: str,
    safe_message: str,
) -> OpenAIStructuredOutputError:
    if isinstance(error, (openai.APIConnectionError, openai.APITimeoutError)):
        retryable = True
        code = f"{code_prefix}_temporarily_unavailable"
    elif isinstance(error, openai.APIStatusError):
        retryable = error.status_code in {408, 409, 429} or error.status_code >= 500
        code = f"{code_prefix}_request_failed"
    else:
        retryable = False
        code = f"{code_prefix}_request_failed"
    return OpenAIStructuredOutputError(code, safe_message, retryable=retryable)
