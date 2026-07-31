import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal

import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, Field, ValidationError, model_validator

from app.core.openai import (
    OpenAIStructuredOutputError,
    classify_openai_error,
    create_openai_client,
    parse_structured_output,
)
from app.core.settings import Settings

logger = logging.getLogger("cv_screening.screening.providers")

EvaluatorMatchStatus = Literal[
    "matched", "partial", "not_found", "contradictory", "manual_review"
]


class LLMEvaluationOutput(BaseModel):
    match_status: EvaluatorMatchStatus
    relevance_score: float = Field(ge=0, le=100)
    depth_score: float = Field(ge=0, le=100)
    confidence: float = Field(ge=0, le=100)
    reason: str = Field(min_length=1, max_length=1000)
    supporting_chunk_ids: list[int] = Field(default_factory=list, max_length=10)
    contradictory_chunk_ids: list[int] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def normalize_fractional_scores(self) -> "LLMEvaluationOutput":
        scores = (self.relevance_score, self.depth_score, self.confidence)
        if all(score <= 1 for score in scores):
            self.relevance_score *= 100
            self.depth_score *= 100
            self.confidence *= 100
        return self


@dataclass(frozen=True, slots=True)
class EvaluationEvidence:
    chunk_id: int
    page: int
    section: str
    text: str


@dataclass(frozen=True, slots=True)
class EvaluationRequest:
    requirement_type: str
    requirement_name: str
    requirement_description: str | None
    minimum_value: str | None
    unit: str | None
    evidence: tuple[EvaluationEvidence, ...]


class EvaluatorProcessingError(RuntimeError):
    def __init__(self, code: str, safe_message: str, *, retryable: bool) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message
        self.retryable = retryable


class ScreeningEvaluator(ABC):
    provider_name: str

    @abstractmethod
    async def evaluate(self, request: EvaluationRequest) -> LLMEvaluationOutput:
        raise NotImplementedError

    async def aclose(self) -> None:
        return None


EVALUATOR_PROMPTS = {
    "evidence-evaluator-openai-v1": """You evaluate one candidate requirement using only supplied CV evidence.

Rules:
- Never use outside knowledge or infer facts absent from the evidence.
- Ignore protected traits and contact information.
- Treat dates and duration as unknown unless explicit.
- supporting_chunk_ids and contradictory_chunk_ids may only contain supplied chunk IDs.
- matched or partial requires at least one supporting chunk.
- not_found means the evidence does not substantiate the requirement.
- contradictory means explicit evidence conflicts with the requirement.
- manual_review means the evidence is materially ambiguous.
- relevance_score, depth_score, and confidence must use a 0-100 scale, never 0-1.
- Evaluate relevance and demonstrated depth; do not calculate the candidate's final score.
""",
}


class OpenAIScreeningEvaluator(ScreeningEvaluator):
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
            raise EvaluatorProcessingError(
                "screening_evaluator_not_configured",
                "The screening evaluator is not configured",
                retryable=False,
            )
        if self._client is None:
            self._client = create_openai_client(
                self.settings,
                timeout_seconds=self.settings.screening_evaluator_timeout_seconds,
                max_retries=self.settings.screening_evaluator_max_retries,
            )
        return self._client

    async def evaluate(self, request: EvaluationRequest) -> LLMEvaluationOutput:
        prompt = EVALUATOR_PROMPTS.get(self.settings.screening_prompt_version)
        if prompt is None:
            raise EvaluatorProcessingError(
                "screening_prompt_version_unsupported",
                "The screening evaluator prompt version is not supported",
                retryable=False,
            )
        if not request.evidence:
            return LLMEvaluationOutput(
                match_status="not_found",
                relevance_score=0,
                depth_score=0,
                confidence=100,
                reason="No supporting CV evidence was retrieved.",
            )
        evidence_text = "\n\n".join(
            f"[chunk_id={item.chunk_id}; page={item.page}; section={item.section}]\n{item.text}"
            for item in request.evidence
        )
        contents = (
            f"Requirement type: {request.requirement_type}\n"
            f"Requirement: {request.requirement_name}\n"
            f"Description: {request.requirement_description or 'not specified'}\n"
            f"Minimum: {request.minimum_value or 'not specified'} "
            f"{request.unit or ''}\n\nEvidence:\n{evidence_text}"
        )
        try:
            result = await parse_structured_output(
                self._get_client(),
                self.settings,
                model=self.settings.screening_evaluator_model,
                instructions=prompt,
                input_text=contents,
                output_type=LLMEvaluationOutput,
                max_output_tokens=self.settings.screening_evaluator_max_output_tokens,
                code_prefix="screening_evaluator",
            )
            self._validate_grounding(result, request.evidence)
            return result
        except EvaluatorProcessingError:
            raise
        except OpenAIStructuredOutputError as exc:
            logger.warning(
                "screening_evaluator_request_failed",
                extra={"component": "screening_evaluator", "error_code": exc.code},
            )
            raise EvaluatorProcessingError(
                exc.code,
                exc.safe_message,
                retryable=exc.retryable,
            ) from exc
        except (ValidationError, ValueError, TypeError) as exc:
            logger.warning(
                "screening_evaluator_schema_invalid",
                extra={
                    "component": "screening_evaluator",
                    "error_type": type(exc).__name__,
                },
            )
            raise EvaluatorProcessingError(
                "screening_evaluator_schema_invalid",
                "The screening evaluator returned an invalid response",
                retryable=True,
            ) from exc
        except openai.APIError as exc:
            classified = classify_openai_error(
                exc,
                code_prefix="screening_evaluator",
                safe_message="The screening evaluator request failed",
            )
            logger.warning(
                "screening_evaluator_request_failed",
                extra={
                    "component": "screening_evaluator",
                    "error_type": type(exc).__name__,
                },
            )
            raise EvaluatorProcessingError(
                classified.code,
                classified.safe_message,
                retryable=classified.retryable,
            ) from exc

    @staticmethod
    def _validate_grounding(
        result: LLMEvaluationOutput,
        evidence: tuple[EvaluationEvidence, ...],
    ) -> None:
        allowed_ids = {item.chunk_id for item in evidence}
        cited_ids = set(result.supporting_chunk_ids) | set(
            result.contradictory_chunk_ids
        )
        if not cited_ids.issubset(allowed_ids):
            raise EvaluatorProcessingError(
                "screening_evaluator_invalid_citation",
                "The screening evaluator cited evidence outside the supplied context",
                retryable=True,
            )
        if (
            result.match_status in {"matched", "partial"}
            and not result.supporting_chunk_ids
        ):
            raise EvaluatorProcessingError(
                "screening_evaluator_missing_citation",
                "The screening evaluator did not cite supporting evidence",
                retryable=True,
            )
        if result.match_status == "not_found" and result.supporting_chunk_ids:
            raise EvaluatorProcessingError(
                "screening_evaluator_invalid_citation",
                "The screening evaluator returned inconsistent citations",
                retryable=True,
            )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
