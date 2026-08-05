from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest
from pydantic import BaseModel

import app.core.openai as openai_module
from app.core.openai import (
    OpenAIStructuredOutputError,
    classify_openai_error,
    create_openai_client,
    parse_structured_output,
    require_parsed_output,
)
from app.core.settings import Settings


class ExampleOutput(BaseModel):
    value: str


@pytest.mark.asyncio
async def test_custom_openai_base_url_uses_chat_completions_structured_output() -> None:
    calls: dict[str, Any] = {}

    class Responses:
        async def parse(self, **_kwargs: Any) -> Any:
            raise AssertionError(
                "Responses API must not be used for a compatible gateway"
            )

    class Completions:
        async def create(self, **kwargs: Any) -> Any:
            calls.update(kwargs)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content='{"value":"ok"}',
                            refusal=None,
                        )
                    )
                ]
            )

    client = SimpleNamespace(
        responses=Responses(),
        chat=SimpleNamespace(completions=Completions()),
    )
    settings = Settings(
        _env_file=None,
        openai_api_key="server-only",
        openai_base_url="https://api.kagiro.test/v1",
        openai_api_mode="auto",
    )

    result = await parse_structured_output(
        client,
        settings,
        model="gateway/gpt",
        instructions="Return the requested schema.",
        input_text="test",
        output_type=ExampleOutput,
        max_output_tokens=512,
        code_prefix="test",
    )

    assert result == ExampleOutput(value="ok")
    assert calls["response_format"] == {"type": "json_object"}
    assert calls["messages"][0]["role"] == "system"
    assert "Return the requested schema." in calls["messages"][0]["content"]
    assert '"value"' in calls["messages"][0]["content"]
    assert calls["messages"][1] == {"role": "user", "content": "test"}


@pytest.mark.asyncio
async def test_malformed_gateway_response_becomes_retryable_domain_error() -> None:
    class Completions:
        async def create(self, **_kwargs: Any) -> Any:
            raise TypeError("'NoneType' object is not iterable")

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=Completions()),
    )
    settings = Settings(
        _env_file=None,
        openai_api_key="server-only",
        openai_base_url="https://api.kagiro.test/v1",
        openai_api_mode="auto",
    )

    with pytest.raises(OpenAIStructuredOutputError) as error:
        await parse_structured_output(
            client,
            settings,
            model="gateway/gpt",
            instructions="Return the requested schema.",
            input_text="test",
            output_type=ExampleOutput,
            max_output_tokens=512,
            code_prefix="test",
        )

    assert error.value.code == "test_malformed_response"
    assert error.value.retryable is True


def test_openai_client_uses_server_side_timeout_and_retry_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    fake_client = object()

    def fake_constructor(**kwargs: Any) -> object:
        captured.update(kwargs)
        return fake_client

    monkeypatch.setattr(openai_module, "AsyncOpenAI", fake_constructor)
    client = create_openai_client(
        Settings(
            _env_file=None,
            openai_api_key="server-only",
            openai_base_url="https://api.openai.test/v1",
        ),
        timeout_seconds=12,
        max_retries=4,
    )

    assert client is fake_client
    assert captured == {
        "api_key": "server-only",
        "base_url": "https://api.openai.test/v1",
        "timeout": 12,
        "max_retries": 4,
    }


def test_openai_client_fails_closed_without_api_key() -> None:
    with pytest.raises(OpenAIStructuredOutputError) as error:
        create_openai_client(Settings(_env_file=None, openai_api_key=None))

    assert error.value.code == "openai_not_configured"
    assert error.value.retryable is False


def test_structured_output_requires_completed_parsed_response() -> None:
    parsed = require_parsed_output(
        SimpleNamespace(status="completed", output_parsed={"value": "ok"}),
        ExampleOutput,
        code_prefix="test",
    )
    assert parsed == ExampleOutput(value="ok")

    with pytest.raises(OpenAIStructuredOutputError) as incomplete:
        require_parsed_output(
            SimpleNamespace(status="incomplete", output_parsed=None),
            ExampleOutput,
            code_prefix="test",
        )
    assert incomplete.value.code == "test_incomplete"
    assert incomplete.value.retryable is True

    with pytest.raises(OpenAIStructuredOutputError) as empty:
        require_parsed_output(
            SimpleNamespace(status="completed", output_parsed=None),
            ExampleOutput,
            code_prefix="test",
        )
    assert empty.value.code == "test_refused_or_empty"
    assert empty.value.retryable is False


@pytest.mark.parametrize(
    ("error", "expected_retryable"),
    [
        (
            openai.APIConnectionError(
                request=httpx.Request("POST", "https://api.openai.test")
            ),
            True,
        ),
        (
            openai.RateLimitError(
                "rate limited",
                response=httpx.Response(
                    429,
                    request=httpx.Request("POST", "https://api.openai.test"),
                ),
                body=None,
            ),
            True,
        ),
        (
            openai.BadRequestError(
                "bad request",
                response=httpx.Response(
                    400,
                    request=httpx.Request("POST", "https://api.openai.test"),
                ),
                body=None,
            ),
            False,
        ),
    ],
)
def test_openai_error_classification(
    error: openai.APIError,
    expected_retryable: bool,
) -> None:
    classified = classify_openai_error(
        error,
        code_prefix="provider",
        safe_message="Provider request failed",
    )
    assert classified.retryable is expected_retryable
    assert classified.safe_message == "Provider request failed"
