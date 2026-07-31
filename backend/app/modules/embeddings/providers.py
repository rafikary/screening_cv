import asyncio
import logging
import math
from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.settings import Settings

logger = logging.getLogger("cv_screening.embeddings.provider")


class EmbeddingProcessingError(RuntimeError):
    def __init__(self, code: str, safe_message: str, *, retryable: bool) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message
        self.retryable = retryable


class EmbeddingProvider(ABC):
    provider_name: str
    model_name: str

    @abstractmethod
    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    @abstractmethod
    async def embed_query(self, text: str) -> list[float]: ...

    @abstractmethod
    async def embed_queries(self, texts: list[str]) -> list[list[float]]: ...

    async def aclose(self) -> None:
        return None


class _EmbeddingItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    index: int = Field(ge=0)
    embedding: list[float] = Field(min_length=1)


class _EmbeddingResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: list[_EmbeddingItem] = Field(min_length=1)
    model: str | None = None


def validated_vectors(
    vectors: Sequence[Sequence[float]],
    *,
    expected_count: int,
    normalize: bool,
) -> list[list[float]]:
    if len(vectors) != expected_count:
        raise EmbeddingProcessingError(
            "embedding_count_mismatch",
            "The embedding provider returned an unexpected vector count",
            retryable=True,
        )
    dimension = len(vectors[0]) if vectors else 0
    if dimension <= 0 or any(len(vector) != dimension for vector in vectors):
        raise EmbeddingProcessingError(
            "embedding_dimension_invalid",
            "The embedding provider returned inconsistent vector dimensions",
            retryable=True,
        )

    output: list[list[float]] = []
    for vector in vectors:
        values = [float(value) for value in vector]
        if not all(math.isfinite(value) for value in values):
            raise EmbeddingProcessingError(
                "embedding_values_invalid",
                "The embedding provider returned non-finite vector values",
                retryable=True,
            )
        if normalize:
            magnitude = math.sqrt(sum(value * value for value in values))
            if magnitude == 0:
                raise EmbeddingProcessingError(
                    "embedding_zero_vector",
                    "The embedding provider returned a zero vector",
                    retryable=True,
                )
            values = [value / magnitude for value in values]
        output.append(values)
    return output


class OpenRouterEmbeddingProvider(EmbeddingProvider):
    provider_name = "openrouter"

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        if not settings.openrouter_api_key:
            raise EmbeddingProcessingError(
                "embedding_provider_not_configured",
                "The embedding provider is not configured",
                retryable=False,
            )
        self.model_name = settings.embedding_model
        self._api_key = settings.openrouter_api_key
        self._base_url = settings.openrouter_base_url.rstrip("/")
        self._http_referer = settings.openrouter_http_referer
        self._app_title = settings.openrouter_app_title
        self._max_retries = settings.embedding_max_retries
        self._retry_base_seconds = settings.embedding_retry_base_seconds
        self._normalize = settings.embedding_normalize
        self._input_type_enabled = settings.embedding_input_type_enabled
        self._client = client or httpx.AsyncClient(timeout=settings.embedding_timeout_seconds)
        self._owns_client = client is None

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self._embed(texts, input_type="search_document")

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self.embed_queries([text])
        return vectors[0]

    async def embed_queries(self, texts: list[str]) -> list[list[float]]:
        return await self._embed(texts, input_type="search_query")

    async def _embed(
        self,
        texts: list[str],
        *,
        input_type: Literal["search_document", "search_query"],
    ) -> list[list[float]]:
        if not texts or any(not text.strip() for text in texts):
            raise EmbeddingProcessingError(
                "embedding_input_invalid",
                "Embedding input must contain non-empty text",
                retryable=False,
            )
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "X-Title": self._app_title,
        }
        if self._http_referer:
            headers["HTTP-Referer"] = self._http_referer
        payload = {
            "model": self.model_name,
            "input": texts,
            "encoding_format": "float",
        }
        if self._input_type_enabled:
            payload["input_type"] = input_type

        for attempt in range(self._max_retries + 1):
            try:
                response = await self._client.post(
                    f"{self._base_url}/embeddings",
                    headers=headers,
                    json=payload,
                )
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt < self._max_retries:
                    await asyncio.sleep(self._retry_base_seconds * (2**attempt))
                    continue
                raise EmbeddingProcessingError(
                    "embedding_provider_unavailable",
                    "The embedding provider could not be reached",
                    retryable=True,
                ) from exc

            if response.is_success:
                try:
                    parsed = _EmbeddingResponse.model_validate(response.json())
                    ordered = sorted(parsed.data, key=lambda item: item.index)
                    if [item.index for item in ordered] != list(range(len(texts))):
                        raise ValueError("embedding indices are incomplete")
                    return validated_vectors(
                        [item.embedding for item in ordered],
                        expected_count=len(texts),
                        normalize=self._normalize,
                    )
                except (ValueError, ValidationError) as exc:
                    raise EmbeddingProcessingError(
                        "embedding_response_invalid",
                        "The embedding provider returned an invalid response",
                        retryable=True,
                    ) from exc

            retryable = response.status_code in {408, 429, 500, 502, 503, 504, 529}
            if retryable and attempt < self._max_retries:
                retry_after = response.headers.get("Retry-After")
                try:
                    delay = float(retry_after) if retry_after else self._retry_base_seconds * (2**attempt)
                except ValueError:
                    delay = self._retry_base_seconds * (2**attempt)
                logger.warning(
                    "embedding_provider_retry",
                    extra={
                        "component": "embedding_provider",
                        "provider": self.provider_name,
                        "model": self.model_name,
                        "status_code": response.status_code,
                        "attempt": attempt + 1,
                    },
                )
                await asyncio.sleep(max(0.0, min(delay, 60.0)))
                continue
            code = {
                401: "embedding_authentication_failed",
                402: "embedding_credits_exhausted",
                403: "embedding_permission_denied",
                404: "embedding_model_unavailable",
                429: "embedding_rate_limited",
            }.get(response.status_code, "embedding_provider_failed")
            raise EmbeddingProcessingError(
                code,
                "The embedding provider rejected the request",
                retryable=retryable,
            )

        raise AssertionError("Embedding retry loop exited unexpectedly")


def create_embedding_provider(
    settings: Settings,
    *,
    provider_name: str | None = None,
    model_name: str | None = None,
) -> EmbeddingProvider:
    selected_provider = provider_name or settings.embedding_provider
    if selected_provider != "openrouter":
        raise EmbeddingProcessingError(
            "embedding_provider_unsupported",
            "The indexed embedding provider is not supported",
            retryable=False,
        )
    provider_settings = settings.model_copy(
        update={
            "embedding_provider": selected_provider,
            "embedding_model": model_name or settings.embedding_model,
        }
    )
    return OpenRouterEmbeddingProvider(provider_settings)
