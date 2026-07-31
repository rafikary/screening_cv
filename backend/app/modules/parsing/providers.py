import logging
from typing import Any

import llama_cloud
import openai
from llama_cloud import AsyncLlamaCloud
from openai import AsyncOpenAI
from pydantic import ValidationError

from app.core.openai import (
    OpenAIStructuredOutputError,
    classify_openai_error,
    create_openai_client,
    parse_structured_output,
)
from app.core.settings import Settings
from app.modules.parsing.schemas import (
    CandidateProfileExtraction,
    ExtractionMetadata,
    ParsedPage,
    ProfileExtractionResult,
    ProviderParseResult,
)

logger = logging.getLogger("cv_screening.parsing.providers")


class ProviderProcessingError(RuntimeError):
    def __init__(self, code: str, safe_message: str, *, retryable: bool) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message
        self.retryable = retryable


PROFILE_PROMPTS = {
    "candidate-profile-openai-v1": """You extract a structured candidate profile from normalized CV text.

Rules:
- Return only data supported by the supplied text. Use null or an empty list when absent.
- Never infer age, gender, religion, ethnicity, marital status, health, or other protected traits.
- Ignore photos, contact details, and home addresses.
- Every skill and experience must include an exact, verbatim source_text substring and its source_page.
- Page markers use the form <!-- page:N -->. Do not invent page numbers.
- Distinguish skill mentions from demonstrated project or professional usage.
- evidence_level: 1=mention only, 2=education/course, 3=project usage, 4=professional usage or leadership.
- Dates must be explicit YYYY-MM values. Use null and dates_ambiguous=true when the source is unclear.
- Set is_current=true only when the source explicitly says present/current/sekarang.
- Do not calculate total experience; the backend calculates it deterministically.
- Keep the summary factual and concise.
""",
}


class LlamaParseAdapter:
    provider_name = "llamaparse"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def configured(self) -> bool:
        return bool(self.settings.llama_cloud_api_key)

    async def parse(
        self, *, file_name: str, mime_type: str, content: bytes
    ) -> ProviderParseResult:
        if not self.configured:
            raise ProviderProcessingError(
                "llama_parse_not_configured",
                "LlamaParse is not configured",
                retryable=False,
            )
        client = AsyncLlamaCloud(
            api_key=self.settings.llama_cloud_api_key,
            base_url=self.settings.llama_cloud_base_url,
            timeout=self.settings.llama_cloud_request_timeout_seconds,
            max_retries=self.settings.llama_cloud_max_retries,
        )
        kwargs: dict[str, Any] = {
            "upload_file": (file_name, content, mime_type),
            "tier": self.settings.llama_parse_tier,
            "version": self.settings.llama_parse_version,
            "expand": ["markdown", "metadata"],
            "timeout": self.settings.llama_parse_timeout_seconds,
            "verbose": False,
        }
        if self.settings.llama_cloud_project_id:
            kwargs["project_id"] = self.settings.llama_cloud_project_id
        try:
            result = await client.parsing.parse(**kwargs)
            if result.job.status != "COMPLETED":
                raise ProviderProcessingError(
                    "llama_parse_incomplete",
                    "LlamaParse did not complete the document",
                    retryable=result.job.status not in {"FAILED", "CANCELLED"},
                )
            confidence_by_page = {
                page.page_number: page.confidence
                for page in (result.metadata.pages if result.metadata else [])
            }
            pages = [
                ParsedPage(
                    page_number=page.page_number,
                    markdown=page.markdown if page.success else "",
                    success=page.success,
                    confidence=confidence_by_page.get(page.page_number),
                )
                for page in (result.markdown.pages if result.markdown else [])
            ]
            if not pages or not any(
                page.success and page.markdown.strip() for page in pages
            ):
                raise ProviderProcessingError(
                    "llama_parse_empty_output",
                    "LlamaParse returned no usable page content",
                    retryable=True,
                )
            metadata: dict[str, object] = {
                "page_count": len(pages),
                "successful_page_count": sum(1 for page in pages if page.success),
                "tier": result.job.tier or self.settings.llama_parse_tier,
            }
            return ProviderParseResult(
                pages=pages,
                provider_job_id=result.job.id,
                parser_provider=self.provider_name,
                parser_version=f"{self.settings.llama_parse_tier}:{self.settings.llama_parse_version}",
                ocr_used=None,
                metadata=metadata,
            )
        except ProviderProcessingError:
            raise
        except (
            llama_cloud.APIConnectionError,
            llama_cloud.APITimeoutError,
            llama_cloud.InternalServerError,
            llama_cloud.PollingError,
            llama_cloud.PollingTimeoutError,
            llama_cloud.RateLimitError,
        ) as exc:
            logger.warning(
                "llama_parse_retryable_failure",
                extra={"component": "llama_parse", "error_type": type(exc).__name__},
            )
            raise ProviderProcessingError(
                "llama_parse_temporarily_unavailable",
                "LlamaParse is temporarily unavailable",
                retryable=True,
            ) from exc
        except llama_cloud.APIStatusError as exc:
            retryable = exc.status_code >= 500 or exc.status_code == 429
            logger.warning(
                "llama_parse_api_failure",
                extra={"component": "llama_parse", "error_type": type(exc).__name__},
            )
            raise ProviderProcessingError(
                "llama_parse_request_failed",
                "LlamaParse rejected the document"
                if not retryable
                else "LlamaParse is temporarily unavailable",
                retryable=retryable,
            ) from exc
        except (llama_cloud.APIError, ValidationError, ValueError, TypeError) as exc:
            logger.warning(
                "llama_parse_invalid_response",
                extra={"component": "llama_parse", "error_type": type(exc).__name__},
            )
            raise ProviderProcessingError(
                "llama_parse_invalid_response",
                "LlamaParse returned an invalid response",
                retryable=False,
            ) from exc
        finally:
            await client.close()


class OpenAICandidateProfileExtractor:
    provider_name = "openai"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: AsyncOpenAI | None = None

    @property
    def configured(self) -> bool:
        return (
            bool(self.settings.openai_api_key)
            and not self.settings.screening_disable_ai
        )

    def _get_client(self) -> AsyncOpenAI:
        if not self.configured:
            raise ProviderProcessingError(
                "profile_extractor_not_configured",
                "Candidate profile extraction is not configured",
                retryable=False,
            )
        if self._client is None:
            self._client = create_openai_client(self.settings)
        return self._client

    async def extract(self, sanitized_text: str) -> ProfileExtractionResult:
        if not self.configured:
            raise ProviderProcessingError(
                "profile_extractor_not_configured",
                "Candidate profile extraction is not configured",
                retryable=False,
            )
        prompt = PROFILE_PROMPTS.get(self.settings.candidate_profile_prompt_version)
        if prompt is None:
            raise ProviderProcessingError(
                "profile_prompt_version_unsupported",
                "Candidate profile prompt version is not supported",
                retryable=False,
            )
        if not sanitized_text.strip():
            raise ProviderProcessingError(
                "profile_source_empty",
                "The parsed document has no extractable content",
                retryable=False,
            )

        try:
            profile = await parse_structured_output(
                self._get_client(),
                self.settings,
                model=self.settings.candidate_profile_model,
                instructions=prompt,
                input_text=sanitized_text,
                output_type=CandidateProfileExtraction,
                max_output_tokens=self.settings.candidate_profile_max_output_tokens,
                code_prefix="profile",
            )
            return ProfileExtractionResult(
                profile=profile,
                metadata=ExtractionMetadata(
                    provider=self.provider_name,
                    model=self.settings.candidate_profile_model,
                    prompt_version=self.settings.candidate_profile_prompt_version,
                ),
            )
        except OpenAIStructuredOutputError as exc:
            logger.warning(
                "candidate_profile_provider_failure",
                extra={"component": "profile_extraction", "error_code": exc.code},
            )
            raise ProviderProcessingError(
                exc.code,
                exc.safe_message,
                retryable=exc.retryable,
            ) from exc
        except (ValidationError, ValueError, TypeError) as exc:
            logger.warning(
                "candidate_profile_schema_invalid",
                extra={
                    "component": "profile_extraction",
                    "error_type": type(exc).__name__,
                },
            )
            raise ProviderProcessingError(
                "profile_schema_invalid",
                "Candidate profile output did not match the required schema",
                retryable=True,
            ) from exc
        except openai.APIError as exc:
            classified = classify_openai_error(
                exc,
                code_prefix="profile_provider",
                safe_message="Candidate profile extraction request failed",
            )
            logger.warning(
                "candidate_profile_provider_failure",
                extra={
                    "component": "profile_extraction",
                    "error_type": type(exc).__name__,
                },
            )
            raise ProviderProcessingError(
                classified.code,
                classified.safe_message,
                retryable=classified.retryable,
            ) from exc

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
