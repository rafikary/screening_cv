import logging
import re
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
    "candidate-profile-openai-v2": """You extract a structured candidate profile from normalized CV text.

Rules:
- Return only data explicitly supported by the supplied CV text. Use null or an empty list when absent.
- Never infer age, gender, religion, ethnicity, marital status, health, or other protected traits.
- Ignore photos, contact details, and home addresses.
- Every skill and experience must cite the smallest useful contiguous quote from the CV in source_text.
- Copy source_text character-for-character, including markdown punctuation. Never paraphrase, join non-adjacent lines, or repair spelling.
- Never cite synthetic section headings such as "## skills", page-marker comments, or redaction placeholders as evidence.
- Page markers use the form <!-- page:N -->. source_page must be the marker governing the quoted CV text. Do not invent page numbers.
- Omit a skill or experience when no direct quote can support it.
- Distinguish skill mentions from demonstrated project or professional usage.
- evidence_level: 1=mention only, 2=education/course, 3=project usage, 4=professional usage or leadership.
- Dates must be explicit YYYY-MM values. Use null and dates_ambiguous=true when the source is unclear.
- Set is_current=true only when the source explicitly says present/current/sekarang.
- Do not calculate total experience; the backend calculates it deterministically.
- Keep the summary factual and concise.
""",
    "candidate-profile-openai-v3": """Extract factual candidate profile data from the supplied CV.

Use only information explicitly present in the CV. Do not infer protected traits, do not use contact details, and do not write a resume or provide advice. Every skill and experience needs a direct CV quote and the page marker for that quote. Omit unsupported skills or experiences. Keep the summary factual and concise.
""",
}

PROFILE_GATEWAY_JSON_CONTRACT = """Return only one JSON object, with no Markdown or commentary.
Allowed top-level keys: summary, education_level, skills, experiences.
Each skill must contain: name, canonical_name, evidence_level (integer 1 to 4), experience_months (integer or null), source_section (string or null), source_page (positive integer), source_text (exact CV quote).
Each experience must contain: company (string or null), position (string or null), start_date (YYYY-MM or null), end_date (YYYY-MM or null), is_current (boolean), dates_ambiguous (boolean), description (string or null), source_page (positive integer), source_text (exact CV quote).
Use null when a value is not explicit. Return no more than 16 skills and 8 experiences. Keep each quote and description under 300 characters. Do not add fields."""

PROFILE_GATEWAY_RETRY_CONTRACT = """Return only one compact JSON object, with no Markdown or commentary.
Allowed top-level keys: summary, education_level, skills, experiences.
Return a maximum 8 skills and 4 experiences. Each item must use only direct CV text, source_page, and a source_text quote under 240 characters. Set descriptions to null. Omit anything unsupported. Do not add fields."""

PROFILE_RETRY_INPUT_MAX_CHARS = 24_000

_MONTH_VALUE = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])$")


def _bounded_text(value: object, maximum: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text[:maximum] or None


def _positive_page(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else 1


def _evidence_level(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 4:
        return value
    label = str(value or "").casefold()
    if any(token in label for token in ("professional", "leadership", "work")):
        return 4
    if "project" in label:
        return 3
    if any(token in label for token in ("education", "course", "certif")):
        return 2
    return 1


def _experience_months(value: object) -> int | None:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1200:
        return value
    return None


def _month_or_none(value: object) -> str | None:
    text = _bounded_text(value, 7)
    return text if text and _MONTH_VALUE.fullmatch(text) else None


def _boolean(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.casefold() == "true")


def normalize_profile_gateway_output(payload: object) -> object:
    if not isinstance(payload, dict):
        raise TypeError("Profile output must be a JSON object")

    skills: list[dict[str, object]] = []
    raw_skills = payload.get("skills")
    if isinstance(raw_skills, list):
        for item in raw_skills:
            if not isinstance(item, dict):
                continue
            name = _bounded_text(item.get("name"), 200)
            source_text = _bounded_text(item.get("source_text"), 2000)
            if not name or not source_text:
                continue
            skills.append(
                {
                    "name": name,
                    "canonical_name": _bounded_text(item.get("canonical_name"), 200)
                    or name,
                    "evidence_level": _evidence_level(item.get("evidence_level")),
                    "experience_months": _experience_months(item.get("experience_months")),
                    "source_section": _bounded_text(item.get("source_section"), 120),
                    "source_page": _positive_page(item.get("source_page")),
                    "source_text": source_text,
                }
            )

    experiences: list[dict[str, object]] = []
    raw_experiences = payload.get("experiences")
    if isinstance(raw_experiences, list):
        for item in raw_experiences:
            if not isinstance(item, dict):
                continue
            company = _bounded_text(item.get("company"), 300)
            position = _bounded_text(item.get("position"), 300)
            source_text = _bounded_text(item.get("source_text"), 2000)
            if (not company and not position) or not source_text:
                continue
            start_date = _month_or_none(item.get("start_date"))
            end_date = _month_or_none(item.get("end_date"))
            is_current = _boolean(item.get("is_current")) or str(
                item.get("end_date") or ""
            ).casefold() in {"present", "current", "sekarang"}
            experiences.append(
                {
                    "company": company,
                    "position": position,
                    "start_date": start_date,
                    "end_date": None if is_current else end_date,
                    "is_current": is_current,
                    "dates_ambiguous": _boolean(item.get("dates_ambiguous"))
                    or (item.get("start_date") is not None and start_date is None)
                    or (
                        not is_current
                        and item.get("end_date") is not None
                        and end_date is None
                    ),
                    "description": _bounded_text(item.get("description"), 4000),
                    "source_page": _positive_page(item.get("source_page")),
                    "source_text": source_text,
                }
            )

    return {
        "summary": _bounded_text(payload.get("summary"), 3000),
        "education_level": _bounded_text(payload.get("education_level"), 120),
        "skills": skills,
        "experiences": experiences,
    }


def compact_profile_input(sanitized_text: str, *, max_chars: int) -> str:
    if len(sanitized_text) <= max_chars:
        return sanitized_text

    blocks = [
        block.strip()
        for block in re.split(r"(?=^##\s)", sanitized_text, flags=re.MULTILINE)
        if block.strip()
    ]
    priority = {
        "experience": 0,
        "skills": 1,
        "projects": 2,
        "education": 3,
        "summary": 4,
    }

    def rank(block: str) -> int:
        heading = block.splitlines()[0].removeprefix("##").strip().casefold()
        return priority.get(heading, len(priority))

    ordered = sorted(enumerate(blocks), key=lambda item: (rank(item[1]), item[0]))
    compacted: list[str] = []
    remaining = max_chars
    for index, (_, block) in enumerate(ordered):
        separator_size = 2 if compacted else 0
        if remaining <= separator_size:
            break
        remaining_blocks = len(ordered) - index
        allowance = max(1, (remaining - separator_size) // remaining_blocks)
        fragment = block[:allowance].rstrip()
        if fragment:
            compacted.append(fragment)
            remaining -= len(fragment) + separator_size
    return "\n\n".join(compacted)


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
                "layout_quality_gate": "resume-section-layout-v1",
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

    def _gateway_reasoning_options(self) -> dict[str, object] | None:
        if self.settings.candidate_profile_model.casefold().startswith("deepseek-"):
            return {"reasoning_effort": "none"}
        return None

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
                    gateway_json_contract=PROFILE_GATEWAY_JSON_CONTRACT,
                    output_normalizer=normalize_profile_gateway_output,
                    gateway_extra_body=self._gateway_reasoning_options(),
                )
            except OpenAIStructuredOutputError as exc:
                if exc.code != "profile_refused_or_empty" or not exc.retryable:
                    raise
                compacted_input = compact_profile_input(
                    sanitized_text,
                    max_chars=PROFILE_RETRY_INPUT_MAX_CHARS,
                )
                logger.warning(
                    "candidate_profile_retry_with_compact_contract",
                    extra={
                        "component": "profile_extraction",
                        "input_chars": len(sanitized_text),
                        "retry_input_chars": len(compacted_input),
                    },
                )
                profile = await parse_structured_output(
                    self._get_client(),
                    self.settings,
                    model=self.settings.candidate_profile_model,
                    instructions=prompt,
                    input_text=compacted_input,
                    output_type=CandidateProfileExtraction,
                    max_output_tokens=self.settings.candidate_profile_max_output_tokens,
                    code_prefix="profile",
                    gateway_json_contract=PROFILE_GATEWAY_RETRY_CONTRACT,
                    output_normalizer=normalize_profile_gateway_output,
                    gateway_extra_body=self._gateway_reasoning_options(),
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
