from typing import Any
from urllib.parse import urlparse

import openai
from openai import AsyncOpenAI
from pydantic import BaseModel

from app.core.settings import Settings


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
) -> StructuredOutput:
    mode = _structured_api_mode(settings)
    try:
        if mode == "responses":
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

        completion = await client.chat.completions.parse(
            model=model,
            messages=[
                {"role": "system", "content": instructions},
                {"role": "user", "content": input_text},
            ],
            response_format=output_type,
            max_completion_tokens=max_output_tokens,
        )
    except (AttributeError, TypeError) as exc:
        raise OpenAIStructuredOutputError(
            f"{code_prefix}_malformed_response",
            "The configured OpenAI-compatible provider returned an invalid structured response",
            retryable=True,
        ) from exc

    choices = getattr(completion, "choices", None)
    if not choices:
        raise OpenAIStructuredOutputError(
            f"{code_prefix}_malformed_response",
            "The configured OpenAI-compatible provider returned an invalid structured response",
            retryable=True,
        )
    message = choices[0].message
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
